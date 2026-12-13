"""Mock APIs: route matching and static responses.

A mock route is data only - method, path template, status, headers and a JSON body (optionally documented
by a JSON schema that the body is checked against when saved). There is no templating and no scripting, so
a mock can never execute code. Mock responses are served from this server's origin, so they are locked down:
JSON or plain text only, ``Content-Security-Policy: sandbox``, ``nosniff``, and headers that could affect the
application (cookies, CSP, CORS, redirects, HSTS, framing) cannot be set.
"""

from __future__ import annotations

import json
import re
import secrets
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.engine.engine import MockReply
from app.models import MockRoute, MockServer

_SEGMENT = re.compile(r"^(\{[A-Za-z_][A-Za-z0-9_]{0,63}\}|[A-Za-z0-9._~!$&'()*+,;=:@%-]+)$")
_HEADER_NAME = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]{1,128}$")
BLOCKED_RESPONSE_HEADERS = frozenset(
    {
        "set-cookie", "content-length", "transfer-encoding", "connection", "content-security-policy",
        "content-security-policy-report-only", "location", "refresh", "strict-transport-security",
        "x-frame-options", "x-content-type-options", "content-encoding", "content-disposition", "link",
        "service-worker-allowed", "clear-site-data", "cross-origin-opener-policy",
        "cross-origin-embedder-policy", "cross-origin-resource-policy", "permissions-policy", "server",
        "keep-alive", "upgrade", "trailer", "www-authenticate", "proxy-authenticate", "alt-svc",
    }
)  # fmt: skip
ALLOWED_CONTENT_TYPES = ("application/json", "application/problem+json", "text/plain")
MOCK_SECURITY_HEADERS = [
    ("Content-Security-Policy", "default-src 'none'; sandbox; frame-ancestors 'none'"),
    ("X-Content-Type-Options", "nosniff"),
    ("Cache-Control", "no-store"),
    ("X-APIAtlas-Mock", "true"),
]


def new_slug() -> str:
    return "m" + secrets.token_urlsafe(18).replace("-", "a").replace("_", "b")


def validate_path(path: str) -> str | None:
    if not path.startswith("/") or len(path) > 500:
        return "The path must start with '/' (500 characters at most)."
    if path == "/":
        return None
    for segment in path.strip("/").split("/"):
        if not segment or not _SEGMENT.match(segment):
            return f"'{segment}' is not a valid path segment. Use letters, digits and {{name}} placeholders."
    return None


def validate_headers(headers: list[dict[str, Any]]) -> str | None:
    if len(headers) > 30:
        return "At most 30 response headers."
    for h in headers:
        name, value = str(h.get("key") or ""), str(h.get("value") or "")
        if not _HEADER_NAME.match(name):
            return f"'{name[:40]}' is not a valid header name."
        lower = name.lower()
        if lower in BLOCKED_RESPONSE_HEADERS or lower.startswith(("access-control-", "sec-", "proxy-")):
            return f"The {name} header cannot be set on a mock response."
        if lower == "content-type" and not value.lower().startswith(ALLOWED_CONTENT_TYPES):
            return "Content-Type must be application/json, application/problem+json or text/plain."
        if any(c in value for c in "\r\n\0") or len(value) > 2000:
            return f"The value of {name} is not allowed."
    return None


def _match(template: str, path: str) -> int | None:
    """Specificity score when ``path`` matches ``template`` (higher is more specific), else None."""
    t_parts = [p for p in template.strip("/").split("/") if p]
    p_parts = [p for p in path.strip("/").split("/") if p]
    if len(t_parts) != len(p_parts):
        return None
    score = 0
    for t, p in zip(t_parts, p_parts, strict=True):
        if t.startswith("{") and t.endswith("}"):
            continue
        if t != p:
            return None
        score += 1
    return score


def reply_for(route: MockRoute) -> MockReply:
    headers = [(str(h["key"]), str(h["value"])) for h in route.headers or [] if h.get("key")]
    content_type = next((v for k, v in headers if k.lower() == "content-type"), "application/json")
    headers = [(k, v) for k, v in headers if k.lower() != "content-type"]
    if route.status_code in (204, 304) or route.body is None:
        body = b""
    elif content_type.startswith("text/plain") and isinstance(route.body, str):
        body = route.body.encode("utf-8")
    else:
        body = json.dumps(route.body, ensure_ascii=False).encode("utf-8")
    if body:
        headers.append(
            ("Content-Type", content_type if "charset" in content_type else f"{content_type}; charset=utf-8")
        )
    return MockReply(route.status_code, headers + MOCK_SECURITY_HEADERS, body)


def find_reply(db: Session, slug: str, method: str, path: str) -> MockReply | None:
    mock = db.scalar(select(MockServer).where(MockServer.slug == slug))
    if mock is None or not mock.enabled:
        return None
    routes = db.scalars(
        select(MockRoute)
        .where(MockRoute.mock_id == mock.id, MockRoute.enabled.is_(True))
        .order_by(MockRoute.position)
    ).all()
    lookup_method = "GET" if method == "HEAD" else method
    best: tuple[int, MockRoute] | None = None
    path_matched = False
    for route in routes:
        score = _match(route.path, path)
        if score is None:
            continue
        path_matched = True
        if route.method != lookup_method:
            continue
        if best is None or score > best[0]:
            best = (score, route)
    if best is not None:
        return reply_for(best[1])
    message = "Method not allowed by this mock." if path_matched else "No mock route matches this path."
    status = 405 if path_matched else 404
    body = json.dumps({"error": message, "mock": mock.name}).encode()
    return MockReply(
        status, [("Content-Type", "application/json; charset=utf-8"), *MOCK_SECURITY_HEADERS], body
    )


def split_mock_path(full_path: str) -> tuple[str, str] | None:
    """'/mock/<slug>/a/b?x=1' -> (slug, '/a/b')."""
    path = full_path.split("?", 1)[0]
    parts = path.split("/", 3)
    if len(parts) < 3 or parts[1] != "mock" or not parts[2]:
        return None
    rest = "/" + parts[3] if len(parts) > 3 else "/"
    return parts[2], rest


def engine_handler(db: Session) -> Any:
    """A mock handler for the request engine: answers this server's own /mock/ URLs in-process."""

    def handle(method: str, full_path: str, _headers: dict[str, str]) -> MockReply | None:
        parsed = split_mock_path(full_path)
        if parsed is None:
            return None
        return find_reply(db, parsed[0], method, parsed[1])

    return handle


def mock_url(base: str, slug: str) -> str:
    return f"{base.rstrip('/')}/mock/{slug}"


def is_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
        return True
    except ValueError:
        return False
