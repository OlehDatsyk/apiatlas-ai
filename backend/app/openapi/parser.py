"""OpenAPI 3.0 / 3.1 and Swagger 2.0 import: structural validation and endpoint extraction.

Supported: OpenAPI 3.0.x and 3.1.x, Swagger (OpenAPI) 2.0, as JSON or YAML. Documents are validated with
APIAtlas's own structural rules (required fields, path templates vs. path parameters, parameter locations,
response codes, operationId uniqueness, local $ref resolution, security requirement names) - this is not a
full meta-schema validation, and README.md says so.

Nothing is dropped silently: every element APIAtlas does not interpret (callbacks, webhooks, links, external
references, OAuth2 flows, non-default parameter serialisation, TRACE operations, ...) is reported as an issue
with its JSON pointer, and the original text is stored unchanged.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.openapi.loader import load_text
from app.openapi.refs import RefError, deref_object, escape, is_local_ref, resolve_ref

SUPPORTED_METHODS = ("get", "put", "post", "delete", "options", "head", "patch")
PATH_ITEM_KEYS = {*SUPPORTED_METHODS, "trace", "parameters", "servers", "summary", "description", "$ref"}
OPERATION_KEYS = {
    "tags", "summary", "description", "externalDocs", "operationId", "parameters", "requestBody", "responses",
    "callbacks", "deprecated", "security", "servers", "consumes", "produces", "schemes",
}  # fmt: skip
PARAM_LOCATIONS_3 = ("query", "header", "path", "cookie")
PARAM_LOCATIONS_2 = ("query", "header", "path", "formData", "body")
_RESPONSE_CODE = re.compile(r"^(default|[1-5][0-9]{2}|[1-5]XX)$")
_TEMPLATE = re.compile(r"\{([^{}/]+)\}")


@dataclass
class Issue:
    level: str  # error | warning | info
    code: str
    message: str
    pointer: str = ""

    def to_dict(self) -> dict[str, str]:
        return {"level": self.level, "code": self.code, "message": self.message, "pointer": self.pointer}


@dataclass
class ParsedSpec:
    source_format: str
    spec_version: str
    title: str = ""
    api_version: str = ""
    description: str = ""
    servers: list[dict[str, Any]] = field(default_factory=list)
    security_schemes: list[dict[str, Any]] = field(default_factory=list)
    global_security: list[dict[str, Any]] = field(default_factory=list)
    tags: list[dict[str, Any]] = field(default_factory=list)
    endpoints: list[dict[str, Any]] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)
    document: dict[str, Any] = field(default_factory=dict)

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.level == "error"]

    @property
    def warnings(self) -> list[Issue]:
        return [i for i in self.issues if i.level == "warning"]


class _Ctx:
    def __init__(self, doc: dict[str, Any], version: str) -> None:
        self.doc = doc
        self.version = version
        self.v2 = version == "2.0"
        self.issues: list[Issue] = []
        self._seen: set[tuple[str, str]] = set()

    def add(self, level: str, code: str, message: str, pointer: str = "") -> None:
        key = (code, pointer)
        if key in self._seen:
            return
        self._seen.add(key)
        self.issues.append(Issue(level, code, message, pointer))

    def deref(self, node: Any, pointer: str) -> Any:
        if isinstance(node, dict) and isinstance(node.get("$ref"), str):
            ref = node["$ref"]
            if not is_local_ref(ref):
                self.add(
                    "warning",
                    "external_ref",
                    f"External reference '{ref}' is not fetched; the referenced definition is not available here.",
                    pointer,
                )
                return None
            try:
                target, _ = deref_object(self.doc, node)
            except RefError as exc:
                self.add("error", "unresolved_ref", f"Reference cannot be resolved: {exc}.", pointer)
                return None
            if len(node) > 1 and not self.version.startswith("3.1"):
                self.add(
                    "warning",
                    "ref_siblings_ignored",
                    "Keys next to $ref are ignored in this OpenAPI version.",
                    pointer,
                )
            return target
        return node


def _str(value: Any) -> str:
    return value if isinstance(value, str) else ("" if value is None else str(value))


def _detect_version(doc: dict[str, Any], issues: list[Issue]) -> str | None:
    if "openapi" in doc:
        raw = _str(doc.get("openapi")).strip()
        m = re.match(r"^3\.(\d+)\.(\d+)", raw)
        if not m:
            issues.append(
                Issue(
                    "error",
                    "unsupported_version",
                    f"OpenAPI version '{raw}' is not supported (3.0.x, 3.1.x).",
                    "/openapi",
                )
            )
            return None
        if int(m.group(1)) > 1:
            issues.append(
                Issue(
                    "warning",
                    "newer_version",
                    f"OpenAPI {raw} is newer than 3.1; it was read with 3.1 rules and newer features are not interpreted.",
                    "/openapi",
                )
            )
            return "3.1." + m.group(2)
        return raw
    if "swagger" in doc:
        raw = _str(doc.get("swagger")).strip()
        if raw != "2.0":
            issues.append(
                Issue(
                    "error",
                    "unsupported_version",
                    f"Swagger version '{raw}' is not supported (only 2.0).",
                    "/swagger",
                )
            )
            return None
        return "2.0"
    issues.append(
        Issue(
            "error",
            "not_openapi",
            "This is not an OpenAPI or Swagger document (no 'openapi' or 'swagger' field).",
        )
    )
    return None


def parse_spec(text: str) -> ParsedSpec:
    doc, fmt = load_text(text)
    issues: list[Issue] = []
    version = _detect_version(doc, issues)
    if version is None:
        return ParsedSpec(source_format=fmt, spec_version="", issues=issues, document=doc)
    ctx = _Ctx(doc, version)
    ctx.issues = issues
    out = ParsedSpec(source_format=fmt, spec_version=version, document=doc)

    info = doc.get("info")
    if not isinstance(info, dict):
        ctx.add("error", "missing_info", "The required 'info' object is missing.", "/info")
        info = {}
    else:
        if not _str(info.get("title")).strip():
            ctx.add("error", "missing_title", "info.title is required.", "/info/title")
        if "version" not in info:
            ctx.add("error", "missing_version", "info.version is required.", "/info/version")
    out.title = _str(info.get("title"))[:300]
    out.api_version = _str(info.get("version"))[:100]
    out.description = _str(info.get("description"))[:20_000]

    out.servers = _servers(ctx, doc)
    out.security_schemes = _security_schemes(ctx)
    out.global_security = _security_requirements(ctx, doc.get("security"), "/security", out.security_schemes)
    out.tags = [
        {"name": _str(t.get("name")), "description": _str(t.get("description"))}
        for t in doc.get("tags") or []
        if isinstance(t, dict) and t.get("name")
    ]

    paths = doc.get("paths")
    if paths is None:
        if version.startswith("3.1") and (doc.get("webhooks") or doc.get("components")):
            ctx.add("info", "no_paths", "The document has no 'paths' (allowed in 3.1).", "/paths")
        else:
            ctx.add("error", "missing_paths", "The required 'paths' object is missing.", "/paths")
        paths = {}
    elif not isinstance(paths, dict):
        ctx.add("error", "invalid_paths", "'paths' must be an object.", "/paths")
        paths = {}

    operation_ids: dict[str, str] = {}
    position = 0
    for path, item in paths.items():
        pointer = "/paths/" + escape(path)
        if path.startswith("x-"):
            continue
        if not path.startswith("/"):
            ctx.add("error", "invalid_path", f"Path '{path}' must start with '/'.", pointer)
            continue
        item = ctx.deref(item, pointer)
        if not isinstance(item, dict):
            if item is not None:
                ctx.add("error", "invalid_path_item", f"Path item for '{path}' must be an object.", pointer)
            continue
        for key in item:
            if key not in PATH_ITEM_KEYS and not key.startswith("x-"):
                ctx.add(
                    "warning",
                    "unknown_field",
                    f"Unknown field '{key}' in path item (ignored).",
                    f"{pointer}/{escape(key)}",
                )
        if "trace" in item:
            ctx.add(
                "warning",
                "unsupported_method",
                "TRACE operations are documented but not supported by the request client; this operation was not imported as an endpoint.",
                f"{pointer}/trace",
            )
        path_params = _parameters(ctx, item.get("parameters"), f"{pointer}/parameters")
        path_servers = (
            _server_list(ctx, item.get("servers"), f"{pointer}/servers") if "servers" in item else None
        )
        for method in SUPPORTED_METHODS:
            if method not in item:
                continue
            op_pointer = f"{pointer}/{method}"
            op = item[method]
            if not isinstance(op, dict):
                ctx.add(
                    "error", "invalid_operation", f"{method.upper()} {path} must be an object.", op_pointer
                )
                continue
            if len(out.endpoints) >= 50_000:
                break
            endpoint = _operation(ctx, out, path, method, op, op_pointer, path_params, path_servers)
            endpoint["position"] = position
            position += 1
            op_id = endpoint["operation_id"]
            if op_id:
                if op_id in operation_ids:
                    ctx.add(
                        "error",
                        "duplicate_operation_id",
                        f"operationId '{op_id}' is also used by {operation_ids[op_id]}.",
                        f"{op_pointer}/operationId",
                    )
                else:
                    operation_ids[op_id] = f"{method.upper()} {path}"
            out.endpoints.append(endpoint)

    _document_level_features(ctx)
    out.issues = ctx.issues
    return out


# --------------------------------------------------------------------------- pieces


def _server_vars(url: str, variables: Any) -> str:
    if isinstance(variables, dict):
        for name, var in variables.items():
            if isinstance(var, dict) and "default" in var:
                url = url.replace("{" + name + "}", _str(var["default"]))
    return url


def _server_list(ctx: _Ctx, servers: Any, pointer: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not isinstance(servers, list):
        if servers is not None:
            ctx.add("error", "invalid_servers", "'servers' must be a list.", pointer)
        return out
    for i, server in enumerate(servers):
        if not isinstance(server, dict) or not isinstance(server.get("url"), str):
            ctx.add("error", "invalid_server", "Each server needs a 'url'.", f"{pointer}/{i}")
            continue
        out.append(
            {
                "url": _server_vars(server["url"], server.get("variables")),
                "template": server["url"],
                "description": _str(server.get("description")),
                "variables": server.get("variables") or {},
            }
        )
    return out


def _servers(ctx: _Ctx, doc: dict[str, Any]) -> list[dict[str, Any]]:
    if ctx.v2:
        host = _str(doc.get("host"))
        base = _str(doc.get("basePath")) or ""
        schemes = [s for s in doc.get("schemes") or [] if s in ("http", "https")] or ["https"]
        if not host:
            if base:
                return [
                    {
                        "url": base,
                        "template": base,
                        "description": "basePath (no host in the document)",
                        "variables": {},
                    }
                ]
            return []
        return [
            {
                "url": f"{s}://{host}{base}",
                "template": f"{s}://{host}{base}",
                "description": "",
                "variables": {},
            }
            for s in schemes
        ]
    return _server_list(ctx, doc.get("servers"), "/servers") if "servers" in doc else []


def _security_schemes(ctx: _Ctx) -> list[dict[str, Any]]:
    doc = ctx.doc
    if ctx.v2:
        raw, base = doc.get("securityDefinitions") or {}, "/securityDefinitions"
    else:
        raw, base = (doc.get("components") or {}).get("securitySchemes") or {}, "/components/securitySchemes"
    out: list[dict[str, Any]] = []
    if not isinstance(raw, dict):
        ctx.add("error", "invalid_security_schemes", "Security schemes must be an object.", base)
        return out
    for name, scheme in raw.items():
        pointer = f"{base}/{escape(name)}"
        scheme = ctx.deref(scheme, pointer)
        if not isinstance(scheme, dict):
            continue
        stype = _str(scheme.get("type"))
        entry: dict[str, Any] = {
            "name": name,
            "type": stype,
            "description": _str(scheme.get("description")),
            "supported": True,
            "note": "",
        }
        if stype == "http":
            entry["scheme"] = _str(scheme.get("scheme")).lower()
            entry["bearer_format"] = _str(scheme.get("bearerFormat"))
            if entry["scheme"] not in ("basic", "bearer"):
                entry["supported"] = False
                entry["note"] = (
                    f"HTTP '{entry['scheme']}' authentication must be configured as a manual header."
                )
        elif stype == "basic":  # Swagger 2.0
            entry.update(type="http", scheme="basic")
        elif stype == "apiKey":
            entry["in"] = _str(scheme.get("in"))
            entry["param_name"] = _str(scheme.get("name"))
            if entry["in"] not in ("header", "query", "cookie"):
                ctx.add(
                    "error",
                    "invalid_security_scheme",
                    "apiKey 'in' must be header, query or cookie.",
                    pointer,
                )
            if entry["in"] == "cookie":
                entry["note"] = "Sent as a Cookie header."
        elif stype in ("oauth2", "openIdConnect"):
            entry["supported"] = False
            entry["flows"] = scheme.get("flows") or {
                k: scheme.get(k) for k in ("flow", "authorizationUrl", "tokenUrl", "scopes") if k in scheme
            }
            entry["openid_url"] = _str(scheme.get("openIdConnectUrl"))
            entry["note"] = (
                "APIAtlas does not run OAuth2/OpenID Connect flows. Obtain a token elsewhere and use Bearer auth."
            )
            ctx.add(
                "info",
                "oauth_flow_not_executed",
                f"Security scheme '{name}' ({stype}) is documented; its flow is not executed.",
                pointer,
            )
        elif stype == "mutualTLS":
            entry["supported"] = False
            entry["note"] = "Mutual TLS client certificates are not supported by the request client."
            ctx.add(
                "warning",
                "unsupported_security",
                f"Security scheme '{name}' (mutualTLS) is not supported.",
                pointer,
            )
        else:
            entry["supported"] = False
            entry["note"] = "Unknown security scheme type."
            ctx.add(
                "error",
                "invalid_security_scheme",
                f"Security scheme '{name}' has an unknown type '{stype}'.",
                pointer,
            )
        out.append(entry)
    return out


def _security_requirements(
    ctx: _Ctx, raw: Any, pointer: str, schemes: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        ctx.add("error", "invalid_security", "'security' must be a list.", pointer)
        return []
    names = {s["name"] for s in schemes}
    out = []
    for i, req in enumerate(raw):
        if not isinstance(req, dict):
            continue
        for name in req:
            if name not in names:
                ctx.add(
                    "error",
                    "undefined_security_scheme",
                    f"Security requirement uses undefined scheme '{name}'.",
                    f"{pointer}/{i}",
                )
        out.append({k: v if isinstance(v, list) else [] for k, v in req.items()})
    return out


def _parameters(ctx: _Ctx, raw: Any, pointer: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if raw is None:
        return out
    if not isinstance(raw, list):
        ctx.add("error", "invalid_parameters", "'parameters' must be a list.", pointer)
        return out
    locations = PARAM_LOCATIONS_2 if ctx.v2 else PARAM_LOCATIONS_3
    for i, param in enumerate(raw):
        p_pointer = f"{pointer}/{i}"
        ref = param.get("$ref") if isinstance(param, dict) else None
        param = ctx.deref(param, p_pointer)
        if not isinstance(param, dict):
            continue
        name, location = _str(param.get("name")), _str(param.get("in"))
        if not name or location not in locations:
            ctx.add(
                "error",
                "invalid_parameter",
                f"Parameter needs a 'name' and 'in' ({', '.join(locations)}).",
                p_pointer,
            )
            continue
        entry: dict[str, Any] = {
            "name": name,
            "in": location,
            "required": bool(param.get("required")),
            "description": _str(param.get("description")),
            "deprecated": bool(param.get("deprecated")),
            "ref": ref,
        }
        if location == "path" and param.get("required") is not True and not ctx.v2:
            ctx.add(
                "error",
                "path_param_not_required",
                f"Path parameter '{name}' must have required: true.",
                p_pointer,
            )
        if ctx.v2:
            if location == "body":
                entry["schema"] = param.get("schema")
            else:
                entry["schema"] = {
                    k: param[k]
                    for k in ("type", "format", "items", "enum", "default", "minimum", "maximum", "pattern")
                    if k in param
                }
                if param.get("type") == "file":
                    ctx.add(
                        "warning",
                        "file_upload",
                        f"File parameter '{name}' cannot be uploaded from the request client (text fields only).",
                        p_pointer,
                    )
                if param.get("collectionFormat") not in (None, "csv"):
                    ctx.add(
                        "warning",
                        "serialization",
                        f"collectionFormat '{param.get('collectionFormat')}' of '{name}' is not applied automatically.",
                        p_pointer,
                    )
        else:
            entry["schema"] = param.get("schema")
            if "content" in param:
                entry["content_types"] = list((param.get("content") or {}).keys())
                ctx.add(
                    "warning",
                    "parameter_content",
                    f"Parameter '{name}' uses 'content'; it is sent as a plain value.",
                    p_pointer,
                )
            style, explode = param.get("style"), param.get("explode")
            default_style = "simple" if location in ("path", "header") else "form"
            if (style and style != default_style) or (
                explode is not None and explode != (default_style == "form")
            ):
                ctx.add(
                    "warning",
                    "serialization",
                    f"Parameter '{name}' uses style={style or default_style}, explode={explode}; values are sent as entered (not re-serialised).",
                    p_pointer,
                )
        example = param.get("example")
        if example is None and isinstance(param.get("examples"), dict):
            first = next(iter(param["examples"].values()), None)
            first = ctx.deref(first, f"{p_pointer}/examples")
            if isinstance(first, dict):
                example = first.get("value")
        entry["example"] = example
        out.append(entry)
    return out


def _merge_params(path_level: list[dict[str, Any]], op_level: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged = {(p["in"], p["name"]): p for p in path_level}
    merged.update({(p["in"], p["name"]): p for p in op_level})
    return list(merged.values())


def _media(ctx: _Ctx, content: Any, pointer: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not isinstance(content, dict):
        return out
    for media_type, media in content.items():
        m_pointer = f"{pointer}/{escape(media_type)}"
        if not isinstance(media, dict):
            continue
        example = media.get("example")
        examples = []
        if isinstance(media.get("examples"), dict):
            for ex_name, ex in media["examples"].items():
                ex = ctx.deref(ex, f"{m_pointer}/examples/{escape(ex_name)}")
                if isinstance(ex, dict):
                    if "externalValue" in ex:
                        ctx.add(
                            "warning",
                            "external_example",
                            f"Example '{ex_name}' uses externalValue, which is not fetched.",
                            f"{m_pointer}/examples/{escape(ex_name)}",
                        )
                    examples.append(
                        {"name": ex_name, "summary": _str(ex.get("summary")), "value": ex.get("value")}
                    )
        if "encoding" in media:
            ctx.add(
                "warning",
                "multipart_encoding",
                "Per-field 'encoding' of this media type is not applied.",
                f"{m_pointer}/encoding",
            )
        out.append(
            {
                "media_type": media_type,
                "schema": media.get("schema"),
                "schema_pointer": f"{m_pointer}/schema" if "schema" in media else "",
                "example": example,
                "examples": examples,
            }
        )
    return out


def _operation(
    ctx: _Ctx,
    out: ParsedSpec,
    path: str,
    method: str,
    op: dict[str, Any],
    pointer: str,
    path_params: list[dict[str, Any]],
    path_servers: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    for key in op:
        if key not in OPERATION_KEYS and not key.startswith("x-"):
            ctx.add(
                "warning",
                "unknown_field",
                f"Unknown field '{key}' in {method.upper()} {path} (ignored).",
                f"{pointer}/{escape(key)}",
            )
    params = _merge_params(path_params, _parameters(ctx, op.get("parameters"), f"{pointer}/parameters"))

    declared = {p["name"] for p in params if p["in"] == "path"}
    template = set(_TEMPLATE.findall(path))
    for missing in sorted(template - declared):
        ctx.add(
            "error",
            "undeclared_path_param",
            f"{method.upper()} {path}: path parameter '{missing}' is not declared.",
            pointer,
        )
    for extra in sorted(declared - template):
        ctx.add(
            "error",
            "unused_path_param",
            f"{method.upper()} {path}: path parameter '{extra}' does not appear in the path.",
            pointer,
        )

    request_body: dict[str, Any] | None = None
    if ctx.v2:
        body_params = [p for p in params if p["in"] == "body"]
        form_params = [p for p in params if p["in"] == "formData"]
        consumes = op.get("consumes") or ctx.doc.get("consumes") or ["application/json"]
        if len(body_params) > 1:
            ctx.add(
                "error",
                "multiple_body_params",
                f"{method.upper()} {path} has more than one body parameter.",
                pointer,
            )
        if body_params and form_params:
            ctx.add(
                "error",
                "body_and_form",
                f"{method.upper()} {path} mixes body and formData parameters.",
                pointer,
            )
        if body_params:
            bp = body_params[0]
            request_body = {
                "required": bp["required"],
                "description": bp["description"],
                "content": [
                    {
                        "media_type": ct,
                        "schema": bp.get("schema"),
                        "schema_pointer": "",
                        "example": None,
                        "examples": [],
                    }
                    for ct in consumes
                ],
            }
        elif form_params:
            schema = {
                "type": "object",
                "properties": {p["name"]: p.get("schema") or {} for p in form_params},
                "required": [p["name"] for p in form_params if p["required"]],
            }
            form_types = [c for c in consumes if "form" in c] or ["application/x-www-form-urlencoded"]
            request_body = {
                "required": any(p["required"] for p in form_params),
                "description": "",
                "content": [
                    {
                        "media_type": ct,
                        "schema": schema,
                        "schema_pointer": "",
                        "example": None,
                        "examples": [],
                    }
                    for ct in form_types
                ],
            }
        params = [p for p in params if p["in"] not in ("body", "formData")]
    elif "requestBody" in op:
        rb = ctx.deref(op["requestBody"], f"{pointer}/requestBody")
        if isinstance(rb, dict):
            content = _media(ctx, rb.get("content"), f"{pointer}/requestBody/content")
            if not content:
                ctx.add(
                    "error",
                    "empty_request_body",
                    f"{method.upper()} {path}: requestBody needs 'content'.",
                    f"{pointer}/requestBody",
                )
            request_body = {
                "required": bool(rb.get("required")),
                "description": _str(rb.get("description")),
                "content": content,
            }
        if method in ("get", "head", "delete") and request_body:
            ctx.add(
                "info",
                "body_on_method",
                f"{method.upper()} {path} documents a request body; many servers ignore it.",
                f"{pointer}/requestBody",
            )

    responses: list[dict[str, Any]] = []
    raw_responses = op.get("responses")
    if raw_responses is None:
        level = "warning" if ctx.version.startswith("3.1") else "error"
        ctx.add(level, "missing_responses", f"{method.upper()} {path} has no 'responses'.", pointer)
    elif not isinstance(raw_responses, dict):
        ctx.add(
            "error",
            "invalid_responses",
            f"{method.upper()} {path}: 'responses' must be an object.",
            f"{pointer}/responses",
        )
    else:
        if not raw_responses:
            ctx.add(
                "error",
                "empty_responses",
                f"{method.upper()} {path} must document at least one response.",
                f"{pointer}/responses",
            )
        produces = op.get("produces") or ctx.doc.get("produces") or ["application/json"]
        for code, resp in raw_responses.items():
            r_pointer = f"{pointer}/responses/{escape(code)}"
            if code.startswith("x-"):
                continue
            if not _RESPONSE_CODE.match(code):
                ctx.add("error", "invalid_status_code", f"'{code}' is not a valid response code.", r_pointer)
                continue
            resp = ctx.deref(resp, r_pointer)
            if not isinstance(resp, dict):
                continue
            if "description" not in resp:
                ctx.add(
                    "error",
                    "missing_response_description",
                    f"Response {code} of {method.upper()} {path} needs a description.",
                    r_pointer,
                )
            if ctx.v2:
                content = (
                    [
                        {
                            "media_type": ct,
                            "schema": resp.get("schema"),
                            "schema_pointer": f"{r_pointer}/schema",
                            "example": (resp.get("examples") or {}).get(ct),
                            "examples": [],
                        }
                        for ct in produces
                    ]
                    if "schema" in resp
                    else []
                )
            else:
                content = _media(ctx, resp.get("content"), f"{r_pointer}/content")
            headers = []
            for h_name, header in (resp.get("headers") or {}).items():
                header = ctx.deref(header, f"{r_pointer}/headers/{escape(h_name)}")
                if isinstance(header, dict):
                    headers.append(
                        {
                            "name": h_name,
                            "description": _str(header.get("description")),
                            "schema": header.get("schema")
                            or {k: header[k] for k in ("type", "format") if k in header},
                        }
                    )
            if "links" in resp:
                ctx.add(
                    "warning",
                    "links",
                    f"Response links of {method.upper()} {path} ({code}) are not interpreted.",
                    f"{r_pointer}/links",
                )
            responses.append(
                {
                    "status": code,
                    "description": _str(resp.get("description")),
                    "content": content,
                    "headers": headers,
                }
            )

    if "callbacks" in op:
        ctx.add(
            "warning",
            "callbacks",
            f"Callbacks of {method.upper()} {path} are kept in the original document but not imported as endpoints.",
            f"{pointer}/callbacks",
        )
    security = None
    if "security" in op:
        security = _security_requirements(
            ctx, op.get("security"), f"{pointer}/security", out.security_schemes
        )
    servers = path_servers if path_servers is not None else []
    if "servers" in op:
        servers = _server_list(ctx, op.get("servers"), f"{pointer}/servers")

    tags = [t for t in op.get("tags") or [] if isinstance(t, str)]
    endpoint: dict[str, Any] = {
        "method": method.upper(),
        "path": path,
        "operation_id": _str(op.get("operationId"))[:300],
        "summary": _str(op.get("summary")),
        "description": _str(op.get("description")),
        "tags": tags,
        "deprecated": bool(op.get("deprecated")),
        "parameters": params,
        "request_body": request_body,
        "responses": responses,
        "security": security,
        "servers": servers,
        "pointer": pointer,
    }
    endpoint["search_text"] = " ".join(
        [
            endpoint["method"],
            path,
            endpoint["operation_id"],
            endpoint["summary"],
            " ".join(tags),
            endpoint["description"][:2000],
        ]
    ).lower()
    return endpoint


def _document_level_features(ctx: _Ctx) -> None:
    doc = ctx.doc
    if isinstance(doc.get("webhooks"), dict) and doc["webhooks"]:
        ctx.add(
            "warning",
            "webhooks",
            f"{len(doc['webhooks'])} webhook(s) are kept in the original document but not imported as endpoints.",
            "/webhooks",
        )
    dialect = doc.get("jsonSchemaDialect")
    if dialect and dialect != "https://spec.openapis.org/oas/3.1/dialect/base":
        ctx.add(
            "warning",
            "schema_dialect",
            f"jsonSchemaDialect '{dialect}' is not used; schemas are validated as JSON Schema 2020-12.",
            "/jsonSchemaDialect",
        )
    # Walk once for external refs and schema features we keep but do not interpret.
    counts = {"x": 0, "discriminator": 0, "xml": 0}
    stack: list[tuple[Any, str]] = [(doc, "")]
    visited = 0
    while stack and visited < 500_000:
        node, pointer = stack.pop()
        visited += 1
        if isinstance(node, dict):
            for key, value in node.items():
                child = f"{pointer}/{escape(str(key))}"
                if key == "$ref" and isinstance(value, str) and not is_local_ref(value):
                    ctx.add(
                        "warning", "external_ref", f"External reference '{value}' is not fetched.", pointer
                    )
                elif key == "$ref" and isinstance(value, str):
                    try:
                        resolve_ref(doc, value)
                    except RefError as exc:
                        ctx.add("error", "unresolved_ref", f"Reference cannot be resolved: {exc}.", pointer)
                if isinstance(key, str) and key.startswith("x-"):
                    counts["x"] += 1
                if key == "discriminator":
                    counts["discriminator"] += 1
                if key == "xml" and isinstance(value, dict):
                    counts["xml"] += 1
                if isinstance(value, dict | list):
                    stack.append((value, child))
        elif isinstance(node, list):
            for i, value in enumerate(node):
                if isinstance(value, dict | list):
                    stack.append((value, f"{pointer}/{i}"))
    if counts["x"]:
        ctx.add(
            "info",
            "vendor_extensions",
            f"{counts['x']} vendor extension(s) (x-...) are kept in the original but not interpreted.",
        )
    if counts["discriminator"]:
        ctx.add(
            "info",
            "discriminator",
            f"{counts['discriminator']} discriminator(s) are shown but validation relies on oneOf/anyOf only.",
        )
    if counts["xml"]:
        ctx.add(
            "info",
            "xml_objects",
            f"{counts['xml']} XML object(s) are kept; XML bodies are not validated against schemas.",
        )
