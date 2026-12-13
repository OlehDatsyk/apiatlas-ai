"""Turn an imported endpoint into a request draft, and a spec into Markdown documentation.

Everything here is derived from the specification only. Values the spec does not give (ids, tokens) become
``{{variable}}`` placeholders, never invented data.
"""

from __future__ import annotations

import json
import re
from typing import Any

from app.models import ApiSpec, Endpoint
from app.openapi.refs import example_from_schema

_VAR_NAME = re.compile(r"[^A-Za-z0-9_]")


def _var(name: str) -> str:
    return "{{" + (_VAR_NAME.sub("_", name) or "value") + "}}"


def base_url(endpoint: Endpoint, spec: ApiSpec) -> str:
    servers = endpoint.servers or spec.servers or []
    url = str(servers[0]["url"]) if servers else ""
    if url.startswith(("http://", "https://")):
        return url.rstrip("/")
    return "{{baseUrl}}" + url.rstrip("/")


def _param_value(param: dict[str, Any], doc: dict[str, Any]) -> str:
    if param.get("example") is not None:
        value = param["example"]
    else:
        value = example_from_schema(doc, param.get("schema"))
        if value in (None, "string", 0) and param.get("in") in ("path", "header", "cookie", "query"):
            return _var(str(param["name"]))
    if isinstance(value, list):
        return ",".join(str(v) for v in value)
    if isinstance(value, bool):
        return "true" if value else "false"
    return "" if value is None else str(value)


def auth_from_security(endpoint: Endpoint, spec: ApiSpec) -> tuple[dict[str, Any], list[str]]:
    """Auth config for the first documented security requirement, with placeholder credentials."""
    requirements = endpoint.security if endpoint.security is not None else spec.global_security
    notes: list[str] = []
    if not requirements:
        return {"type": "none"}, notes
    schemes = {s["name"]: s for s in spec.security_schemes}
    first = requirements[0]
    if not first:
        notes.append("Authentication is optional for this endpoint.")
        return {"type": "none"}, notes
    name = next(iter(first))
    scheme = schemes.get(name)
    if scheme is None:
        return {"type": "none"}, [f"Security scheme '{name}' is not defined in the specification."]
    if scheme["type"] == "http" and scheme.get("scheme") == "bearer":
        return {"type": "bearer", "token": "{{token}}"}, notes
    if scheme["type"] == "http" and scheme.get("scheme") == "basic":
        return {"type": "basic", "username": "{{username}}", "password": "{{password}}"}, notes
    if scheme["type"] == "apiKey" and scheme.get("in") in ("header", "query"):
        return {
            "type": "api_key",
            "key_name": scheme.get("param_name") or name,
            "key_value": "{{apiKey}}",
            "location": scheme["in"],
        }, notes
    if scheme["type"] in ("oauth2", "openIdConnect"):
        notes.append(
            f"'{name}' uses {scheme['type']}: obtain an access token and store it as the 'token' secret."
        )
        return {"type": "bearer", "token": "{{token}}"}, notes
    notes.append(f"'{name}' ({scheme['type']}) must be configured manually.")
    return {"type": "none"}, notes


def request_draft(endpoint: Endpoint, spec: ApiSpec) -> dict[str, Any]:
    doc = spec.document or {}
    path = endpoint.path
    query, headers, cookies = [], [], []
    for param in endpoint.parameters:
        value = _param_value(param, doc)
        if param["in"] == "path":
            path = path.replace("{" + param["name"] + "}", value)
        elif param["in"] == "query":
            query.append({"key": param["name"], "value": value, "enabled": bool(param.get("required"))})
        elif param["in"] == "header":
            if param["name"].lower() in ("authorization", "content-type", "accept"):
                continue
            headers.append({"key": param["name"], "value": value, "enabled": bool(param.get("required"))})
        elif param["in"] == "cookie":
            cookies.append(f"{param['name']}={value}")
    if cookies:
        headers.append({"key": "Cookie", "value": "; ".join(cookies), "enabled": True})

    body: dict[str, Any] = {"mode": "none", "raw": "", "form": []}
    rb = endpoint.request_body
    if rb and rb.get("content"):
        media = next((m for m in rb["content"] if "json" in m["media_type"]), rb["content"][0])
        mt = media["media_type"]
        example = media.get("example")
        if example is None and media.get("examples"):
            example = media["examples"][0].get("value")
        if example is None:
            example = example_from_schema(doc, media.get("schema"))
        if "json" in mt:
            body = {
                "mode": "json",
                "raw": json.dumps(example if example is not None else {}, indent=2),
                "form": [],
            }
        elif "x-www-form-urlencoded" in mt or "multipart" in mt:
            fields = example if isinstance(example, dict) else {}
            body = {
                "mode": "form_urlencoded" if "urlencoded" in mt else "multipart",
                "raw": "",
                "form": [
                    {"key": k, "value": "" if v is None else str(v), "enabled": True}
                    for k, v in fields.items()
                ],
            }
        elif "xml" in mt:
            body = {"mode": "xml", "raw": example if isinstance(example, str) else "", "form": []}
        else:
            body = {"mode": "text", "raw": example if isinstance(example, str) else "", "form": []}
        if mt not in ("application/json",) and body["mode"] in ("json", "text", "xml"):
            headers.append({"key": "Content-Type", "value": mt, "enabled": True})
    auth, notes = auth_from_security(endpoint, spec)
    return {
        "name": endpoint.summary[:200] or f"{endpoint.method} {endpoint.path}",
        "request": {
            "method": endpoint.method,
            "url": base_url(endpoint, spec) + path,
            "query": query,
            "headers": headers,
            "body": body,
            "auth": {**{"type": "none"}, **auth},
            "timeout_ms": None,
            "follow_redirects": True,
        },
        "notes": notes,
        "source": "specification",
    }


# --------------------------------------------------------------------------- documentation


def _schema_line(schema: Any) -> str:
    if not isinstance(schema, dict):
        return ""
    if "$ref" in schema:
        return f"`{str(schema['$ref']).rsplit('/', 1)[-1]}`"
    stype = schema.get("type", "")
    if stype == "array" and isinstance(schema.get("items"), dict):
        return f"array of {_schema_line(schema['items'])}"
    fmt = schema.get("format")
    return f"`{stype}`" + (f" ({fmt})" if fmt else "") if stype else ""


def _md(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ").strip()


def markdown_docs(spec: ApiSpec, endpoints: list[Endpoint]) -> str:
    lines = [f"# {spec.title or spec.name}", ""]
    if spec.api_version:
        lines.append(f"Version: {spec.api_version}  ")
    lines.append(
        f"Specification: {'Swagger' if spec.spec_version == '2.0' else 'OpenAPI'} {spec.spec_version} ({spec.source_format.upper()})"
    )
    lines += [
        "",
        "_Generated by APIAtlas AI from the imported specification. Nothing here is AI-generated._",
        "",
    ]
    if spec.description:
        lines += [spec.description.strip(), ""]
    if spec.servers:
        lines += (
            ["## Servers", ""]
            + [f"- `{s['url']}` {s.get('description', '')}".rstrip() for s in spec.servers]
            + [""]
        )
    if spec.security_schemes:
        lines += ["## Authentication", ""]
        for s in spec.security_schemes:
            detail = s.get("scheme") or s.get("in") or ""
            lines.append(
                f"- **{s['name']}** - {s['type']}{' / ' + detail if detail else ''}. {s.get('description', '')} {s.get('note', '')}".rstrip()
            )
        lines.append("")
    groups: dict[str, list[Endpoint]] = {}
    for ep in endpoints:
        groups.setdefault(ep.tags[0] if ep.tags else "Other", []).append(ep)
    lines += ["## Endpoints", ""]
    for tag, eps in groups.items():
        lines += [f"### {tag}", ""]
        for ep in eps:
            lines.append(f"#### `{ep.method} {ep.path}`" + (" (deprecated)" if ep.deprecated else ""))
            lines.append("")
            if ep.summary:
                lines.append(f"**{ep.summary.strip()}**")
                lines.append("")
            if ep.description:
                lines += [ep.description.strip(), ""]
            if ep.parameters:
                lines += ["| Parameter | In | Required | Type | Description |", "|---|---|---|---|---|"]
                for p in ep.parameters:
                    lines.append(
                        f"| `{p['name']}` | {p['in']} | {'yes' if p.get('required') else 'no'} | {_schema_line(p.get('schema'))} | {_md(p.get('description', ''))} |"
                    )
                lines.append("")
            if ep.request_body:
                types = ", ".join(
                    f"`{m['media_type']}` {_schema_line(m.get('schema'))}"
                    for m in ep.request_body.get("content", [])
                )
                lines += [
                    f"Request body{' (required)' if ep.request_body.get('required') else ''}: {types}",
                    "",
                ]
            if ep.responses:
                lines += ["| Status | Description | Body |", "|---|---|---|"]
                for r in ep.responses:
                    body = ", ".join(
                        _schema_line(m.get("schema")) or f"`{m['media_type']}`" for m in r.get("content", [])
                    )
                    lines.append(f"| {r['status']} | {_md(r.get('description', ''))} | {body} |")
                lines.append("")
    issues = [i for i in spec.issues if i["level"] in ("error", "warning")]
    if issues:
        lines += (
            ["## Import findings", ""]
            + [f"- **{i['level']}** `{i['pointer'] or '/'}`: {i['message']}" for i in issues[:200]]
            + [""]
        )
    return "\n".join(lines)
