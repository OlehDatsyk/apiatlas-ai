"""Local ``$ref`` resolution, schema display/inlining and example generation.

Only local references (``#/...``) are resolved. References to other files or URLs are never fetched (that
would let an uploaded document make the server issue requests); they are reported as unsupported.
"""

from __future__ import annotations

import copy
from typing import Any
from urllib.parse import unquote


class RefError(ValueError):
    pass


def is_local_ref(ref: str) -> bool:
    return ref == "#" or ref.startswith("#/")


def pointer_get(doc: Any, pointer: str) -> Any:
    """Resolve a JSON pointer ('/a/b~1c') inside ``doc``."""
    if pointer in ("", "/"):
        return doc
    node = doc
    for raw in pointer.lstrip("/").split("/"):
        part = unquote(raw).replace("~1", "/").replace("~0", "~")
        if isinstance(node, dict) and part in node:
            node = node[part]
        elif isinstance(node, list) and part.isdigit() and int(part) < len(node):
            node = node[int(part)]
        else:
            raise RefError(f"'{pointer}' does not exist in the document")
    return node


def resolve_ref(doc: dict[str, Any], ref: str) -> Any:
    if not is_local_ref(ref):
        raise RefError(f"external reference '{ref}' is not supported")
    return pointer_get(doc, ref[1:])


def escape(token: str) -> str:
    return token.replace("~", "~0").replace("/", "~1")


def deref_object(doc: dict[str, Any], node: Any, max_hops: int = 20) -> tuple[Any, str | None]:
    """Follow ``$ref`` chains on a non-schema object (parameter, response, ...). Returns (object, last ref)."""
    seen: set[str] = set()
    last: str | None = None
    while isinstance(node, dict) and isinstance(node.get("$ref"), str):
        ref = node["$ref"]
        if ref in seen or len(seen) >= max_hops:
            raise RefError(f"circular reference '{ref}'")
        seen.add(ref)
        last = ref
        node = resolve_ref(doc, ref)
    return node, last


def inline_schema(
    doc: dict[str, Any],
    schema: Any,
    *,
    max_depth: int = 10,
    budget: list[int] | None = None,
    _stack: tuple[str, ...] = (),
) -> Any:
    """A display copy of ``schema`` with local refs inlined. Recursion becomes {"$circular_ref": ref}; very large
    schemas are cut with {"$ref": ref, "$truncated": true}."""
    budget = budget if budget is not None else [4000]
    budget[0] -= 1
    if isinstance(schema, list):
        return [inline_schema(doc, s, max_depth=max_depth, budget=budget, _stack=_stack) for s in schema]
    if not isinstance(schema, dict):
        return schema
    ref = schema.get("$ref")
    if isinstance(ref, str):
        if ref in _stack:
            return {"$circular_ref": ref}
        if budget[0] <= 0 or len(_stack) >= max_depth:
            return {"$ref": ref, "$truncated": True}
        try:
            target = resolve_ref(doc, ref)
        except RefError as exc:
            return {"$ref": ref, "$unresolved": str(exc)}
        siblings = {k: v for k, v in schema.items() if k != "$ref"}
        resolved = inline_schema(doc, target, max_depth=max_depth, budget=budget, _stack=(*_stack, ref))
        if isinstance(resolved, dict):
            resolved = {**resolved, "x-ref": ref, **siblings} if siblings else {**resolved, "x-ref": ref}
        return resolved
    return {
        k: inline_schema(doc, v, max_depth=max_depth, budget=budget, _stack=_stack) for k, v in schema.items()
    }


# --------------------------------------------------------------------------- examples

_STRING_FORMATS = {
    "date-time": "2024-01-01T12:00:00Z",
    "date": "2024-01-01",
    "time": "12:00:00",
    "email": "user@example.com",
    "uuid": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
    "uri": "https://example.com",
    "url": "https://example.com",
    "hostname": "example.com",
    "ipv4": "192.0.2.1",
    "ipv6": "2001:db8::1",
    "byte": "U3dhZ2dlciByb2Nrcw==",
    "binary": "",
    "password": "********",
}


def example_from_schema(doc: dict[str, Any], schema: Any, depth: int = 0, stack: tuple[str, ...] = ()) -> Any:
    """A plausible example value built only from the schema (its example/default/enum/format/type)."""
    if not isinstance(schema, dict) or depth > 8:
        return None
    ref = schema.get("$ref")
    if isinstance(ref, str):
        if ref in stack:
            return None
        try:
            return example_from_schema(doc, resolve_ref(doc, ref), depth + 1, (*stack, ref))
        except RefError:
            return None
    for key in ("example", "const", "default"):
        if key in schema:
            return copy.deepcopy(schema[key])
    examples = schema.get("examples")
    if isinstance(examples, list) and examples:
        return copy.deepcopy(examples[0])
    if isinstance(schema.get("enum"), list) and schema["enum"]:
        return schema["enum"][0]
    for key in ("oneOf", "anyOf"):
        options = schema.get(key)
        if isinstance(options, list) and options:
            return example_from_schema(doc, options[0], depth + 1, stack)
    if isinstance(schema.get("allOf"), list):
        merged: dict[str, Any] = {}
        for part in schema["allOf"]:
            value = example_from_schema(doc, part, depth + 1, stack)
            if isinstance(value, dict):
                merged.update(value)
        if merged:
            return merged
    stype = schema.get("type")
    if isinstance(stype, list):
        stype = next((t for t in stype if t != "null"), None)
    if stype is None and "properties" in schema:
        stype = "object"
    if stype == "object":
        out: dict[str, Any] = {}
        props = schema.get("properties") or {}
        if isinstance(props, dict):
            for name, prop in list(props.items())[:40]:
                if isinstance(prop, dict) and prop.get("readOnly") and depth == 0:
                    continue
                out[name] = example_from_schema(doc, prop, depth + 1, stack)
        return out
    if stype == "array":
        item = example_from_schema(doc, schema.get("items"), depth + 1, stack)
        return [] if item is None else [item]
    if stype == "string":
        return _STRING_FORMATS.get(str(schema.get("format") or ""), "string")
    if stype == "integer":
        return int(schema.get("minimum", 0) or 0)
    if stype == "number":
        return float(schema.get("minimum", 0) or 0)
    if stype == "boolean":
        return True
    if stype == "null":
        return None
    return None


# --------------------------------------------------------------------------- JSON Schema conversion


def to_json_schema(node: Any, version: str) -> Any:
    """Convert OpenAPI 3.0 / Swagger 2.0 schema dialect to JSON Schema (draft 7) for validation.

    nullable / x-nullable -> type: [t, "null"]; boolean exclusiveMinimum/Maximum -> numeric form. 3.1 documents
    already use JSON Schema 2020-12 and are returned unchanged.
    """
    if version.startswith("3.1"):
        return node
    if isinstance(node, list):
        return [to_json_schema(v, version) for v in node]
    if not isinstance(node, dict):
        return node
    out = {k: to_json_schema(v, version) for k, v in node.items()}
    nullable = out.pop("nullable", None) is True or out.pop("x-nullable", None) is True
    if nullable:
        stype = out.get("type")
        if isinstance(stype, str):
            out["type"] = [stype, "null"]
        elif "enum" in out and isinstance(out["enum"], list) and None not in out["enum"]:
            out["enum"] = [*out["enum"], None]
    for bound, flag in (("minimum", "exclusiveMinimum"), ("maximum", "exclusiveMaximum")):
        if out.get(flag) is True and bound in out:
            out[flag] = out.pop(bound)
        elif out.get(flag) is False:
            out.pop(flag)
    if version == "2.0" and out.get("type") == "file":
        out.pop("type")
    return out
