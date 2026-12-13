"""The HTTP request engine.

Safety properties (see SECURITY.md):

* Every URL - the first one and every redirect hop - is validated by ``netguard.check_url`` (scheme, port,
  host syntax, and *every* DNS answer against the private/metadata block lists).
* The connection is pinned to a validated IP address: the URL's host is replaced by the IP, the ``Host``
  header and the TLS SNI/certificate check keep the original name. A second DNS lookup never happens, so DNS
  rebinding cannot swap in an internal address after validation.
* Redirects are followed manually (at most MAX_REDIRECTS); credentials are dropped when a redirect leaves the
  original origin; 301/302/303 turn POST into GET like browsers do.
* Proxy environment variables are ignored (``trust_env=False``); no cookie jar is kept between requests.
* Connect/read timeouts plus a wall-clock deadline that also covers slow "drip" responses.
* The response body is read in chunks and cut at MAX_RESPONSE_BYTES (after decompression, so compression
  bombs are bounded too).
* A process-wide semaphore bounds concurrent outbound requests.
* Secret values (environment secrets and auth credentials) are redacted from everything returned or stored.
"""

from __future__ import annotations

import base64
import codecs
import ipaddress
import json
import secrets
import ssl
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, cast
from urllib.parse import urlencode, urljoin, urlsplit

import httpx

from app.config import get_settings
from app.engine import netguard
from app.engine.spec import RequestSpec, Variables, validate_header_name
from app.services.redaction import REDACTED, is_sensitive_header, redact_values

REDIRECT_CODES = (301, 302, 303, 307, 308)
TEXT_TYPES = ("json", "xml", "text/", "javascript", "x-www-form-urlencoded", "yaml", "csv", "html", "graphql")
MAX_REQUEST_HEADER_BYTES = 64 * 1024
BINARY_PREVIEW_BYTES = 64

# Tests swap in an ``httpx.MockTransport``; production uses a real transport without retries.
transport_factory: Callable[[], httpx.BaseTransport] | None = None
_semaphore_lock = threading.Lock()
_semaphore: threading.BoundedSemaphore | None = None
_semaphore_size = 0


def _slot() -> threading.BoundedSemaphore:
    global _semaphore, _semaphore_size
    size = get_settings().max_concurrent_requests
    with _semaphore_lock:
        if _semaphore is None or _semaphore_size != size:
            _semaphore, _semaphore_size = threading.BoundedSemaphore(size), size
        return _semaphore


def _transport() -> httpx.BaseTransport:
    if transport_factory is not None:
        return transport_factory()
    return httpx.HTTPTransport(retries=0, verify=ssl.create_default_context())


class RequestBuildError(ValueError):
    """The request definition cannot be sent. The message is safe to show."""


@dataclass
class MockReply:
    status_code: int
    headers: list[tuple[str, str]]
    body: bytes


MockHandler = Callable[[str, str, dict[str, str]], MockReply | None]


@dataclass
class ExecutionResult:
    method: str
    url: str
    final_url: str = ""
    status_code: int | None = None
    reason: str = ""
    http_version: str = ""
    headers: list[list[str]] = field(default_factory=list)
    content_type: str = ""
    body_text: str | None = None
    is_binary: bool = False
    binary_preview: str = ""
    json_body: Any = None
    json_valid: bool = False
    size_bytes: int = 0
    truncated: bool = False
    duration_ms: int = 0
    redirects: list[dict[str, Any]] = field(default_factory=list)
    error: dict[str, str] | None = None
    warnings: list[str] = field(default_factory=list)
    request_sent: dict[str, Any] = field(default_factory=dict)
    mocked: bool = False

    @property
    def ok(self) -> bool:
        return self.error is None and self.status_code is not None

    def header(self, name: str) -> str | None:
        name = name.lower()
        for key, value in self.headers:
            if key.lower() == name:
                return value
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "method": self.method,
            "url": self.url,
            "final_url": self.final_url,
            "status_code": self.status_code,
            "reason": self.reason,
            "http_version": self.http_version,
            "headers": self.headers,
            "content_type": self.content_type,
            "body": self.body_text,
            "is_binary": self.is_binary,
            "binary_preview": self.binary_preview,
            "json_valid": self.json_valid,
            "size_bytes": self.size_bytes,
            "truncated": self.truncated,
            "duration_ms": self.duration_ms,
            "redirects": self.redirects,
            "error": self.error,
            "warnings": self.warnings,
            "request": self.request_sent,
            "mocked": self.mocked,
        }


@dataclass
class PreparedRequest:
    method: str
    url: str
    headers: list[tuple[str, str]]
    content: bytes | None
    timeout_ms: int
    follow_redirects: bool
    sensitive_values: list[str]
    auth_header_names: set[str]
    warnings: list[str]


# --------------------------------------------------------------------------- preparation


def _multipart(fields: list[tuple[str, str]]) -> tuple[bytes, str]:
    boundary = "----APIAtlas" + secrets.token_hex(12)
    parts: list[bytes] = []
    for name, value in fields:
        safe = name.replace('"', "%22").replace("\r", "").replace("\n", "")
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{safe}"\r\n\r\n'.encode() + value.encode()
        )
    body = b"\r\n".join(parts) + f"\r\n--{boundary}--\r\n".encode()
    return body, f"multipart/form-data; boundary={boundary}"


def prepare(spec: RequestSpec, variables: Variables | None = None) -> PreparedRequest:
    s = get_settings()
    variables = variables or Variables()
    sub = variables.substitute
    warnings: list[str] = []

    url = sub(spec.url.strip())
    if not url:
        raise RequestBuildError("Enter a URL.")
    if "://" not in url:
        raise RequestBuildError("The URL must start with http:// or https://.")

    headers: list[tuple[str, str]] = []
    names: set[str] = set()
    for kv in spec.headers:
        if not kv.enabled or not kv.key.strip():
            continue
        name = sub(kv.key.strip())
        problem = validate_header_name(name)
        if problem:
            raise RequestBuildError(problem)
        value = sub(kv.value)
        if any(c in value for c in "\r\n\0"):
            raise RequestBuildError(f"The value of the {name} header contains a line break.")
        headers.append((name, value))
        names.add(name.lower())

    query = [(sub(kv.key), sub(kv.value)) for kv in spec.query if kv.enabled and kv.key.strip()]
    sensitive: list[str] = []
    auth_headers: set[str] = set()
    auth = spec.auth
    if auth.type == "bearer":
        token = sub(auth.token).strip()
        if not token:
            raise RequestBuildError("Bearer authentication needs a token.")
        headers.append(("Authorization", f"Bearer {token}"))
        sensitive.append(token)
        auth_headers.add("authorization")
    elif auth.type == "basic":
        user, password = sub(auth.username), sub(auth.password)
        if ":" in user:
            raise RequestBuildError("A Basic auth user name cannot contain ':'.")
        encoded = base64.b64encode(f"{user}:{password}".encode()).decode("ascii")
        headers.append(("Authorization", f"Basic {encoded}"))
        sensitive += [password, encoded]
        auth_headers.add("authorization")
    elif auth.type == "api_key":
        key_name, key_value = sub(auth.key_name).strip(), sub(auth.key_value)
        if not key_name:
            raise RequestBuildError("API key authentication needs a header or parameter name.")
        if auth.location == "header":
            problem = validate_header_name(key_name)
            if problem:
                raise RequestBuildError(problem)
            headers.append((key_name, key_value))
            auth_headers.add(key_name.lower())
        else:
            query.append((key_name, key_value))
        sensitive.append(key_value)
    if auth.type != "none" and "authorization" in names and auth.type in ("bearer", "basic"):
        warnings.append("Both the Auth tab and an Authorization header are set; both were sent.")

    try:
        parsed = httpx.URL(url)
        if query:
            parsed = parsed.copy_merge_params(cast(Any, query))
        final_url = str(parsed)
    except (httpx.InvalidURL, ValueError) as exc:
        raise RequestBuildError("The URL is not valid.") from exc

    content: bytes | None = None
    body = spec.body
    content_type: str | None = None
    if body.mode in ("json", "text", "xml"):
        raw = sub(body.raw)
        if body.mode == "json" and raw.strip():
            try:
                json.loads(raw)
            except ValueError as exc:
                raise RequestBuildError(f"The JSON body is not valid JSON: {exc}") from exc
        content = raw.encode("utf-8")
        content_type = {
            "json": "application/json",
            "text": "text/plain; charset=utf-8",
            "xml": "application/xml",
        }[body.mode]
    elif body.mode == "form_urlencoded":
        pairs = [(sub(kv.key), sub(kv.value)) for kv in body.form if kv.enabled and kv.key.strip()]
        content = urlencode(pairs).encode("ascii")
        content_type = "application/x-www-form-urlencoded"
    elif body.mode == "multipart":
        pairs = [(sub(kv.key), sub(kv.value)) for kv in body.form if kv.enabled and kv.key.strip()]
        content, content_type = _multipart(pairs)
    if content is not None:
        if len(content) > s.max_request_body_bytes:
            raise RequestBuildError(
                f"The request body is larger than the {s.max_request_body_bytes // 1024} KB limit."
            )
        if content_type and "content-type" not in names:
            headers.append(("Content-Type", content_type))
        if spec.method in ("GET", "HEAD") and content:
            warnings.append(f"A {spec.method} request with a body is unusual; many servers ignore it.")

    if sum(len(k) + len(v) for k, v in headers) > MAX_REQUEST_HEADER_BYTES:
        raise RequestBuildError("The request headers are too large (64 KB at most).")
    if not any(k.lower() == "user-agent" for k, _ in headers):
        headers.append(("User-Agent", "APIAtlas/1.0"))
    if not any(k.lower() == "accept" for k, _ in headers):
        headers.append(("Accept", "*/*"))

    if variables.unresolved:
        warnings.append(
            "Unresolved variables (sent literally): " + ", ".join(sorted(variables.unresolved)[:10])
        )
    timeout_ms = min(spec.timeout_ms or s.request_timeout_default_ms, s.request_timeout_max_ms)
    if spec.timeout_ms and spec.timeout_ms > s.request_timeout_max_ms:
        warnings.append(f"The timeout was capped at the server maximum of {s.request_timeout_max_ms} ms.")
    return PreparedRequest(
        method=spec.method,
        url=final_url,
        headers=headers,
        content=content,
        timeout_ms=timeout_ms,
        follow_redirects=spec.follow_redirects,
        sensitive_values=[v for v in sensitive + variables.secret_values if v],
        auth_header_names=auth_headers,
        warnings=warnings,
    )


# --------------------------------------------------------------------------- execution


def _redactor(values: list[str]) -> Callable[[str], str]:
    return lambda text: redact_values(text, values) if text else text


def _safe_headers(headers: list[tuple[str, str]], red: Callable[[str], str]) -> list[list[str]]:
    return [[k, REDACTED if is_sensitive_header(k) else red(v)] for k, v in headers]


def _is_text(content_type: str, data: bytes) -> bool:
    ct = content_type.lower()
    if any(t in ct for t in TEXT_TYPES) or "charset=" in ct:
        return True
    if ct:
        return False
    # No Content-Type: sniff the first bytes.
    sample = data[:4096]
    if b"\0" in sample:
        return False
    try:
        codecs.getincrementaldecoder("utf-8")().decode(sample, final=False)
        return True
    except UnicodeDecodeError:
        return False


def _pinned_url(url: str, ip: str) -> str:
    parts = urlsplit(url)
    host = f"[{ip}]" if ":" in ip else ip
    netloc = host + (f":{parts.port}" if parts.port else "")
    return parts._replace(netloc=netloc).geturl()


def _origin(url: str) -> tuple[str, str, int]:
    p = urlsplit(url)
    scheme = p.scheme.lower()
    return scheme, (p.hostname or "").lower(), p.port or (443 if scheme == "https" else 80)


def _mock_path(url: str) -> str | None:
    """The path below /mock/ when ``url`` points at this server's own mock APIs, else None."""
    base = get_settings().public_base_url
    if not base:
        return None
    if _origin(url) != _origin(base):
        return None
    parts = urlsplit(url)
    if not parts.path.startswith("/mock/"):
        return None
    return parts.path + (f"?{parts.query}" if parts.query else "")


def _fill_body(result: ExecutionResult, data: bytes, encoding: str | None, red: Callable[[str], str]) -> None:
    result.size_bytes = len(data)
    if _is_text(result.content_type, data):
        text = data.decode(encoding or "utf-8", errors="replace")
        result.body_text = red(text)
        if "json" in result.content_type.lower() or text.lstrip()[:1] in ("{", "["):
            try:
                result.json_body = json.loads(text)
                result.json_valid = True
            except ValueError:
                result.json_valid = False
    elif data:
        result.is_binary = True
        result.binary_preview = data[:BINARY_PREVIEW_BYTES].hex(" ")


def execute(
    spec: RequestSpec,
    variables: Variables | None = None,
    *,
    mock_handler: MockHandler | None = None,
) -> ExecutionResult:
    """Send one request. Never raises for network problems: they are reported in ``result.error``."""
    s = get_settings()
    started = time.perf_counter()
    result = ExecutionResult(method=spec.method, url=spec.url)
    try:
        prepared = prepare(spec, variables)
    except RequestBuildError as exc:
        result.error = {"type": "invalid_request", "message": str(exc)}
        return result
    red = _redactor(prepared.sensitive_values)
    result.url = red(prepared.url)
    result.warnings = list(prepared.warnings)
    result.request_sent = {
        "method": prepared.method,
        "url": red(prepared.url),
        "headers": _safe_headers(prepared.headers, red),
        "body": red(prepared.content.decode("utf-8", errors="replace"))[:20_000] if prepared.content else "",
        "timeout_ms": prepared.timeout_ms,
    }

    slot = _slot()
    if not slot.acquire(timeout=5):
        result.error = {
            "type": "busy",
            "message": "The server is sending too many requests. Try again shortly.",
        }
        return result
    try:
        _send(prepared, result, red, mock_handler, started, s.max_redirects, s.max_response_bytes)
    finally:
        slot.release()
        result.duration_ms = int((time.perf_counter() - started) * 1000)
    return result


def _send(
    prepared: PreparedRequest,
    result: ExecutionResult,
    red: Callable[[str], str],
    mock_handler: MockHandler | None,
    started: float,
    max_redirects: int,
    max_bytes: int,
) -> None:
    deadline = started + prepared.timeout_ms / 1000
    method, url, content = prepared.method, prepared.url, prepared.content
    headers = list(prepared.headers)
    first_origin = _origin(url)

    for hop in range(max_redirects + 1):
        # This server's own mock APIs are answered in-process: never through the network.
        mock_path = _mock_path(url) if mock_handler else None
        if mock_path is not None and mock_handler is not None:
            reply = mock_handler(method, mock_path, {k.lower(): v for k, v in headers})
            if reply is None:
                result.error = {"type": "not_found", "message": "No mock API exists at this address."}
                return
            result.mocked = True
            result.final_url = red(url)
            result.status_code = reply.status_code
            result.reason = httpx.codes.get_reason_phrase(reply.status_code)
            result.http_version = "HTTP/1.1"
            result.headers = [[k, red(v)] for k, v in reply.headers]
            result.content_type = result.header("content-type") or ""
            body = b"" if method == "HEAD" else reply.body
            _fill_body(result, body[:max_bytes], "utf-8", red)
            result.truncated = len(body) > max_bytes
            return

        try:
            target = netguard.check_url(url)
        except netguard.TargetError as exc:
            prefix = "" if hop == 0 else f"Redirect to {red(url)} was blocked: "
            result.error = {"type": "blocked", "message": prefix + str(exc)}
            return

        remaining = deadline - time.perf_counter()
        if remaining <= 0:
            result.error = {"type": "timeout", "message": f"No response within {prepared.timeout_ms} ms."}
            return
        send_headers = [(k, v) for k, v in headers if k.lower() != "host"] + [("Host", target.host_header)]
        extensions: dict[str, Any] = {}
        is_ip = _is_ip(target.host)
        if target.scheme == "https" and not is_ip:
            extensions["sni_hostname"] = target.host
        timeout = httpx.Timeout(connect=min(remaining, 10.0), read=remaining, write=remaining, pool=remaining)

        response_meta = _attempt(
            target,
            url,
            method,
            send_headers,
            content,
            extensions,
            timeout,
            result,
            red,
            deadline,
            max_bytes,
            prepared,
        )
        if response_meta is None:
            return  # error already recorded
        status, location = response_meta
        if not (prepared.follow_redirects and status in REDIRECT_CODES and location):
            result.final_url = red(url)
            return
        next_url = urljoin(url, location)
        result.redirects.append({"status": status, "url": red(url), "location": red(next_url)})
        if hop == max_redirects:
            result.error = {
                "type": "too_many_redirects",
                "message": f"Stopped after {max_redirects} redirects.",
            }
            result.final_url = red(url)
            return
        if status == 303 or (status in (301, 302) and method == "POST"):
            if method != "HEAD":
                method = "GET"
            content = None
            headers = [(k, v) for k, v in headers if k.lower() not in ("content-type",)]
        if _origin(next_url) != first_origin:
            # Never forward credentials to another origin.
            headers = [
                (k, v)
                for k, v in headers
                if k.lower() not in prepared.auth_header_names and not is_sensitive_header(k)
            ]
        url = next_url
        result.status_code = None
        result.headers = []


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def _attempt(
    target: netguard.Target,
    url: str,
    method: str,
    headers: list[tuple[str, str]],
    content: bytes | None,
    extensions: dict[str, Any],
    timeout: httpx.Timeout,
    result: ExecutionResult,
    red: Callable[[str], str],
    deadline: float,
    max_bytes: int,
    prepared: PreparedRequest,
) -> tuple[int, str | None] | None:
    """Try the validated addresses in order. Returns (status, location) or None after recording an error."""
    last_error: dict[str, str] | None = None
    for ip in target.ips[:4]:
        pinned = _pinned_url(url, ip)
        try:
            with httpx.Client(
                transport=_transport(), timeout=timeout, follow_redirects=False, trust_env=False
            ) as client:
                request = client.build_request(
                    method, pinned, headers=headers, content=content, extensions=extensions
                )
                response = client.send(request, stream=True)
                try:
                    result.status_code = response.status_code
                    result.reason = response.reason_phrase
                    result.http_version = response.http_version
                    result.headers = [[k, red(v)] for k, v in response.headers.multi_items()]
                    result.content_type = response.headers.get("content-type", "")
                    location = response.headers.get("location")
                    if prepared.follow_redirects and response.status_code in REDIRECT_CODES and location:
                        return response.status_code, location
                    data = bytearray()
                    if method != "HEAD":
                        for chunk in response.iter_bytes():
                            data.extend(chunk)
                            if len(data) > max_bytes:
                                del data[max_bytes:]
                                result.truncated = True
                                result.warnings.append(
                                    f"The response was larger than {max_bytes // 1024} KB; only the first "
                                    f"{max_bytes // 1024} KB were read."
                                )
                                break
                            if time.perf_counter() > deadline:
                                result.error = {
                                    "type": "timeout",
                                    "message": f"The response did not finish within {prepared.timeout_ms} ms.",
                                }
                                break
                    _fill_body(result, bytes(data), response.encoding, red)
                    return response.status_code, location
                finally:
                    response.close()
        except httpx.TimeoutException:
            last_error = {"type": "timeout", "message": f"No response within {prepared.timeout_ms} ms."}
            break
        except httpx.ConnectError as exc:
            message = str(exc) or "connection refused"
            if "CERTIFICATE" in message.upper() or "SSL" in message.upper():
                last_error = {"type": "tls_error", "message": f"TLS/SSL error: {red(message)[:300]}"}
                break
            last_error = {
                "type": "connection_failed",
                "message": f"Could not connect to {target.host}:{target.port} ({red(message)[:200]}).",
            }
            continue
        except httpx.DecodingError as exc:
            last_error = {
                "type": "decoding_error",
                "message": f"The response body could not be decoded: {exc}",
            }
            break
        except (httpx.RemoteProtocolError, httpx.LocalProtocolError) as exc:
            last_error = {"type": "protocol_error", "message": f"HTTP protocol error: {red(str(exc))[:300]}"}
            break
        except httpx.TooManyRedirects:  # pragma: no cover - redirects are handled manually
            last_error = {"type": "too_many_redirects", "message": "Too many redirects."}
            break
        except (httpx.InvalidURL, httpx.UnsupportedProtocol) as exc:
            last_error = {"type": "invalid_url", "message": f"The URL is not valid: {exc}"}
            break
        except httpx.HTTPError as exc:
            last_error = {"type": "network_error", "message": f"{type(exc).__name__}: {red(str(exc))[:300]}"}
            break
        except ssl.SSLError as exc:
            last_error = {"type": "tls_error", "message": f"TLS/SSL error: {exc.reason or exc}"}
            break
    result.status_code = None
    result.error = last_error or {"type": "connection_failed", "message": "Could not connect."}
    return None
