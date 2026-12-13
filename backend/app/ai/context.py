"""Compact, bounded, redacted views of specs, endpoints and responses for AI prompts and rule-based helpers."""

from __future__ import annotations

import json
from typing import Any

from app.models import ApiSpec, Endpoint
from app.openapi.refs import inline_schema
from app.services.redaction import redact


def clip(text: str, limit: int) -> str:
    return (
        text
        if len(text) <= limit
        else text[:limit] + f"\n... [truncated, {len(text) - limit} more characters]"
    )


def endpoint_view(endpoint: Endpoint, spec: ApiSpec, *, schema_budget: int = 600) -> dict[str, Any]:
    doc = spec.document or {}

    def schema(s: Any) -> Any:
        return inline_schema(doc, s, max_depth=6, budget=[schema_budget]) if s else None

    return {
        "method": endpoint.method,
        "path": endpoint.path,
        "operationId": endpoint.operation_id,
        "summary": endpoint.summary,
        "description": endpoint.description[:3000],
        "tags": endpoint.tags,
        "deprecated": endpoint.deprecated,
        "parameters": [
            {
                "name": p["name"],
                "in": p["in"],
                "required": p.get("required", False),
                "description": (p.get("description") or "")[:500],
                "schema": schema(p.get("schema")),
            }
            for p in endpoint.parameters
        ],
        "requestBody": (
            {
                "required": endpoint.request_body.get("required", False),
                "content": [
                    {"mediaType": m["media_type"], "schema": schema(m.get("schema"))}
                    for m in endpoint.request_body.get("content", [])[:3]
                ],
            }
            if endpoint.request_body
            else None
        ),
        "responses": [
            {
                "status": r["status"],
                "description": (r.get("description") or "")[:500],
                "content": [
                    {"mediaType": m["media_type"], "schema": schema(m.get("schema"))}
                    for m in r.get("content", [])[:2]
                ],
            }
            for r in endpoint.responses
        ],
        "security": endpoint.security if endpoint.security is not None else spec.global_security,
        "securitySchemes": [
            {k: s.get(k) for k in ("name", "type", "scheme", "in", "param_name")}
            for s in spec.security_schemes
        ],
    }


def endpoint_facts(endpoint: Endpoint, spec: ApiSpec) -> list[dict[str, str]]:
    """Statements taken directly from the specification (shown as facts, never generated)."""
    ptr = endpoint.pointer
    facts = [
        {
            "text": f"{endpoint.method} {endpoint.path}"
            + (f" - {endpoint.summary}" if endpoint.summary else ""),
            "evidence": ptr,
        }
    ]
    if endpoint.deprecated:
        facts.append({"text": "The operation is marked deprecated.", "evidence": ptr + "/deprecated"})
    required = [p for p in endpoint.parameters if p.get("required")]
    optional = [p for p in endpoint.parameters if not p.get("required")]
    if required:
        facts.append(
            {
                "text": "Required parameters: "
                + ", ".join(f"{p['name']} ({p['in']})" for p in required)
                + ".",
                "evidence": ptr + "/parameters",
            }
        )
    if optional:
        facts.append(
            {
                "text": "Optional parameters: "
                + ", ".join(f"{p['name']} ({p['in']})" for p in optional[:20])
                + ".",
                "evidence": ptr + "/parameters",
            }
        )
    if endpoint.request_body:
        types = ", ".join(m["media_type"] for m in endpoint.request_body.get("content", []))
        facts.append(
            {
                "text": f"Request body ({'required' if endpoint.request_body.get('required') else 'optional'}): {types}.",
                "evidence": ptr + "/requestBody",
            }
        )
    if endpoint.responses:
        facts.append(
            {
                "text": "Documented responses: "
                + ", ".join(
                    f"{r['status']} ({r.get('description') or 'no description'})"
                    for r in endpoint.responses[:12]
                )
                + ".",
                "evidence": ptr + "/responses",
            }
        )
    else:
        facts.append({"text": "No responses are documented.", "evidence": ptr})
    security = endpoint.security if endpoint.security is not None else spec.global_security
    if security:
        names = sorted({n for req in security for n in req})
        facts.append(
            {
                "text": "Authentication: " + (", ".join(names) or "optional") + ".",
                "evidence": ptr + "/security" if endpoint.security is not None else "/security",
            }
        )
    else:
        facts.append({"text": "No authentication is documented for this endpoint.", "evidence": ptr})
    return facts


def spec_facts(spec: ApiSpec, endpoints: list[Endpoint]) -> list[dict[str, str]]:
    methods: dict[str, int] = {}
    for ep in endpoints:
        methods[ep.method] = methods.get(ep.method, 0) + 1
    facts = [
        {
            "text": f"{spec.title or spec.name} {spec.api_version}".strip()
            + f" ({'Swagger' if spec.spec_version == '2.0' else 'OpenAPI'} {spec.spec_version}).",
            "evidence": "/info",
        },
        {
            "text": f"{len(endpoints)} endpoint(s): "
            + ", ".join(f"{n} {m}" for m, n in sorted(methods.items()))
            + ".",
            "evidence": "/paths",
        },
    ]
    if spec.servers:
        facts.append(
            {
                "text": "Servers: " + ", ".join(s["url"] for s in spec.servers[:5]) + ".",
                "evidence": "/servers",
            }
        )
    if spec.security_schemes:
        facts.append(
            {
                "text": "Security schemes: "
                + ", ".join(f"{s['name']} ({s['type']})" for s in spec.security_schemes)
                + ".",
                "evidence": "/components/securitySchemes",
            }
        )
    if spec.tags:
        facts.append(
            {"text": "Tags: " + ", ".join(t["name"] for t in spec.tags[:20]) + ".", "evidence": "/tags"}
        )
    deprecated = sum(1 for ep in endpoints if ep.deprecated)
    if deprecated:
        facts.append({"text": f"{deprecated} endpoint(s) are deprecated.", "evidence": "/paths"})
    if spec.error_count or spec.warning_count:
        facts.append(
            {
                "text": f"Import found {spec.error_count} error(s) and {spec.warning_count} warning(s).",
                "evidence": "",
            }
        )
    return facts


def catalog(endpoints: list[Endpoint], limit: int) -> str:
    lines = [f"{ep.method} {ep.path}" + (f" - {ep.summary[:100]}" if ep.summary else "") for ep in endpoints]
    return clip("\n".join(lines), limit)


def to_json(data: Any, limit: int) -> str:
    return clip(json.dumps(redact(data), ensure_ascii=False, default=str, indent=1), limit)
