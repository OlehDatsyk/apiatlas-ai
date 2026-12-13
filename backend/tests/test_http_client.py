"""The request engine through the API: methods, configuration, auth, bodies, redirects, errors and history."""

from __future__ import annotations

import base64
import json
from typing import Any

import httpx
import pytest

from tests.conftest import PUBLIC_IP, Account, FakeServer

URL = "https://api.example.com"


def echo(request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "method": request.method,
            "url": str(request.url),
            "query": dict(request.url.params),
            "headers": dict(request.headers),
            "body": request.content.decode("utf-8", errors="replace"),
        },
    )


@pytest.fixture
def project(account: Account) -> dict[str, Any]:
    return account.project()


@pytest.mark.parametrize("method", ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
def test_every_method_is_sent(
    account: Account, project: dict[str, Any], api_server: FakeServer, method: str
) -> None:
    api_server.add("api.example.com", method, "/items", echo)
    result = account.execute(project, method=method, url=f"{URL}/items")
    assert result["status_code"] == 200
    assert result["json_valid"] is True
    assert json.loads(result["body"])["method"] == method
    assert api_server.last.method == method


def test_head_reads_no_body(account: Account, project: dict[str, Any], api_server: FakeServer) -> None:
    api_server.add("api.example.com", "HEAD", "/items", httpx.Response(200, headers={"X-Count": "3"}))
    result = account.execute(project, method="HEAD", url=f"{URL}/items")
    assert result["status_code"] == 200
    assert ["x-count", "3"] in result["headers"]
    assert result["size_bytes"] == 0


def test_query_headers_and_json_body(
    account: Account, project: dict[str, Any], api_server: FakeServer
) -> None:
    api_server.add("api.example.com", "POST", "/items", echo)
    result = account.execute(
        project,
        method="post",
        url=f"{URL}/items?existing=1",
        query=[{"key": "page", "value": "2"}, {"key": "off", "value": "x", "enabled": False}],
        headers=[{"key": "X-Trace", "value": "abc"}, {"key": "X-Disabled", "value": "1", "enabled": False}],
        body={"mode": "json", "raw": '{"name": "Rex"}'},
    )
    sent = json.loads(result["body"])
    assert sent["query"] == {"existing": "1", "page": "2"}
    assert sent["headers"]["x-trace"] == "abc"
    assert "x-disabled" not in sent["headers"]
    assert sent["headers"]["content-type"] == "application/json"
    assert json.loads(sent["body"]) == {"name": "Rex"}
    assert sent["headers"]["user-agent"].startswith("APIAtlas/")


def test_request_is_pinned_to_the_validated_address(
    account: Account, project: dict[str, Any], api_server: FakeServer
) -> None:
    api_server.add("api.example.com", "GET", "/pinned", echo)
    account.execute(project, url=f"{URL}/pinned")
    # The engine connects to the address it validated, and names the host only in the Host header / SNI.
    assert api_server.last.url.host == PUBLIC_IP
    assert api_server.last.headers["host"] == "api.example.com"
    assert api_server.last.extensions.get("sni_hostname") == "api.example.com"


def test_form_and_multipart_and_text_bodies(
    account: Account, project: dict[str, Any], api_server: FakeServer
) -> None:
    api_server.add("api.example.com", "POST", "/form", echo)
    form = account.execute(
        project, method="POST", url=f"{URL}/form",
        body={"mode": "form_urlencoded", "form": [{"key": "a", "value": "1 2"}, {"key": "b", "value": "&"}]},
    )  # fmt: skip
    sent = json.loads(form["body"])
    assert sent["headers"]["content-type"] == "application/x-www-form-urlencoded"
    assert sent["body"] == "a=1+2&b=%26"

    multi = account.execute(
        project,
        method="POST",
        url=f"{URL}/form",
        body={"mode": "multipart", "form": [{"key": "field", "value": "v"}]},
    )
    sent = json.loads(multi["body"])
    assert sent["headers"]["content-type"].startswith("multipart/form-data; boundary=")
    assert 'name="field"' in sent["body"]

    text = account.execute(project, method="POST", url=f"{URL}/form", body={"mode": "text", "raw": "hello"})
    assert json.loads(text["body"])["body"] == "hello"


def test_invalid_json_body_is_reported(
    account: Account, project: dict[str, Any], api_server: FakeServer
) -> None:
    result = account.execute(project, method="POST", url=f"{URL}/x", body={"mode": "json", "raw": "{broken"})
    assert result["status_code"] is None
    assert result["error"]["type"] == "invalid_request"
    assert "not valid JSON" in result["error"]["message"]
    assert api_server.requests == []


@pytest.mark.parametrize(
    ("auth", "check"),
    [
        (
            {"type": "bearer", "token": "tok-123456"},
            lambda r: r.headers["authorization"] == "Bearer tok-123456",
        ),
        (
            {"type": "basic", "username": "ann", "password": "pw-secret"},
            lambda r: r.headers["authorization"] == "Basic " + base64.b64encode(b"ann:pw-secret").decode(),
        ),
        (
            {"type": "api_key", "key_name": "X-API-Key", "key_value": "k-999999"},
            lambda r: r.headers["x-api-key"] == "k-999999",
        ),
        (
            {"type": "api_key", "key_name": "api_key", "key_value": "k-999999", "location": "query"},
            lambda r: r.url.params["api_key"] == "k-999999",
        ),
    ],
)
def test_auth_types(
    account: Account, project: dict[str, Any], api_server: FakeServer, auth: dict[str, Any], check: Any
) -> None:
    api_server.add("api.example.com", "GET", "/secure", echo)
    result = account.execute(project, url=f"{URL}/secure", auth=auth)
    assert result["status_code"] == 200
    assert check(api_server.last)
    # Credentials never come back in the response, the stored request or the history.
    secret = auth.get("token") or auth.get("password") or auth.get("key_value")
    assert secret not in json.dumps(result["request"])
    history = account.get(account.p(project, f"/history/{result['history_id']}")).json()
    assert secret not in json.dumps(history)


def test_timeout_is_capped(account: Account, project: dict[str, Any], api_server: FakeServer) -> None:
    api_server.add("api.example.com", "GET", "/t", echo)
    result = account.execute(project, url=f"{URL}/t", timeout_ms=500_000)
    assert result["request"]["timeout_ms"] == 30_000
    assert any("capped" in w for w in result["warnings"])


def test_timeout_and_connection_errors(
    account: Account, project: dict[str, Any], api_server: FakeServer
) -> None:
    api_server.add("api.example.com", "GET", "/slow", lambda r: httpx.ReadTimeout("timed out", request=r))
    api_server.add(
        "api.example.com", "GET", "/down", lambda r: httpx.ConnectError("connection refused", request=r)
    )
    api_server.add(
        "api.example.com",
        "GET",
        "/tls",
        lambda r: httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED]", request=r),
    )
    assert account.execute(project, url=f"{URL}/slow")["error"]["type"] == "timeout"
    down = account.execute(project, url=f"{URL}/down")
    assert down["error"]["type"] == "connection_failed"
    assert down["status_code"] is None
    assert account.execute(project, url=f"{URL}/tls")["error"]["type"] == "tls_error"


@pytest.mark.parametrize(
    ("url", "fragment"),
    [
        ("", "Enter a URL"),
        ("api.example.com/x", "http:// or https://"),
        ("ftp://api.example.com/x", "Only http"),
        ("https://user:pw@api.example.com/x", "Credentials in the URL"),
        ("https://api.example.com:22/x", "non-web service"),
        ("https://nowhere.invalid/x", "could not be resolved"),
    ],
)
def test_invalid_urls(
    account: Account, project: dict[str, Any], api_server: FakeServer, url: str, fragment: str
) -> None:
    result = account.execute(project, url=url)
    assert result["status_code"] is None
    assert fragment in result["error"]["message"]
    assert api_server.requests == []


def test_response_parsing(account: Account, project: dict[str, Any], api_server: FakeServer) -> None:
    api_server.add("api.example.com", "GET", "/json", httpx.Response(200, json={"a": [1, 2]}))
    api_server.add(
        "api.example.com",
        "GET",
        "/bad-json",
        httpx.Response(200, text="{oops", headers={"Content-Type": "application/json"}),
    )
    api_server.add(
        "api.example.com",
        "GET",
        "/bin",
        httpx.Response(200, content=b"\x89PNG\x00\x01", headers={"Content-Type": "image/png"}),
    )
    api_server.add(
        "api.example.com",
        "GET",
        "/text",
        httpx.Response(201, text="plain ok", headers={"Content-Type": "text/plain"}),
    )
    ok = account.execute(project, url=f"{URL}/json")
    assert ok["json_valid"] and json.loads(ok["body"]) == {"a": [1, 2]}
    assert ok["reason"] == "OK"
    bad = account.execute(project, url=f"{URL}/bad-json")
    assert bad["json_valid"] is False and bad["body"] == "{oops"
    binary = account.execute(project, url=f"{URL}/bin")
    assert binary["is_binary"] is True and binary["body"] is None
    assert binary["binary_preview"].startswith("89 50 4e 47")
    text = account.execute(project, url=f"{URL}/text")
    assert text["status_code"] == 201 and text["body"] == "plain ok"


def test_large_responses_are_truncated(
    account: Account, project: dict[str, Any], api_server: FakeServer, settings_env: Any
) -> None:
    settings_env(MAX_RESPONSE_BYTES="2048")
    api_server.add(
        "api.example.com",
        "GET",
        "/big",
        httpx.Response(200, text="x" * 10_000, headers={"Content-Type": "text/plain"}),
    )
    result = account.execute(project, url=f"{URL}/big")
    assert result["truncated"] is True
    assert result["size_bytes"] == 2048
    assert any("larger than" in w for w in result["warnings"])


def test_redirects_are_followed_and_validated(
    account: Account, project: dict[str, Any], api_server: FakeServer
) -> None:
    api_server.add("api.example.com", "GET", "/old", httpx.Response(302, headers={"Location": "/new"}))
    api_server.add("api.example.com", "GET", "/new", httpx.Response(200, json={"ok": True}))
    result = account.execute(project, url=f"{URL}/old")
    assert result["status_code"] == 200
    assert result["final_url"] == f"{URL}/new"
    assert result["redirects"] == [{"status": 302, "url": f"{URL}/old", "location": f"{URL}/new"}]

    no_follow = account.execute(project, url=f"{URL}/old", follow_redirects=False)
    assert no_follow["status_code"] == 302


def test_post_303_becomes_get(account: Account, project: dict[str, Any], api_server: FakeServer) -> None:
    api_server.add("api.example.com", "POST", "/submit", httpx.Response(303, headers={"Location": "/done"}))
    api_server.add("api.example.com", "GET", "/done", echo)
    result = account.execute(project, method="POST", url=f"{URL}/submit", body={"mode": "json", "raw": "{}"})
    sent = json.loads(result["body"])
    assert sent["method"] == "GET" and sent["body"] == ""
    assert "content-type" not in sent["headers"]


def test_credentials_are_dropped_on_cross_origin_redirect(
    account: Account, project: dict[str, Any], api_server: FakeServer
) -> None:
    api_server.add(
        "api.example.com",
        "GET",
        "/go",
        httpx.Response(302, headers={"Location": "https://other.example.org/land"}),
    )
    api_server.add("other.example.org", "GET", "/land", echo)
    result = account.execute(
        project,
        url=f"{URL}/go",
        auth={"type": "bearer", "token": "secret-token-1"},
        headers=[{"key": "X-Api-Token", "value": "hdr-secret"}, {"key": "X-Plain", "value": "keep"}],
    )
    sent = json.loads(result["body"])["headers"]
    assert "authorization" not in sent
    assert "x-api-token" not in sent
    assert sent["x-plain"] == "keep"


def test_redirect_to_private_network_is_blocked(
    account: Account, project: dict[str, Any], api_server: FakeServer
) -> None:
    api_server.add(
        "api.example.com",
        "GET",
        "/r1",
        httpx.Response(302, headers={"Location": "http://169.254.169.254/latest/meta-data"}),
    )
    api_server.add(
        "api.example.com",
        "GET",
        "/r2",
        httpx.Response(301, headers={"Location": "http://127.0.0.1:8080/admin"}),
    )
    for path in ("/r1", "/r2"):
        result = account.execute(project, url=f"{URL}{path}")
        assert result["error"]["type"] == "blocked"
        assert "Redirect to" in result["error"]["message"]
    assert all(r.url.host == PUBLIC_IP for r in api_server.requests)


def test_too_many_redirects(
    account: Account, project: dict[str, Any], api_server: FakeServer, settings_env: Any
) -> None:
    settings_env(MAX_REDIRECTS="2")
    api_server.add("api.example.com", "GET", "/loop", httpx.Response(302, headers={"Location": "/loop"}))
    result = account.execute(project, url=f"{URL}/loop")
    assert result["error"]["type"] == "too_many_redirects"
    assert len(api_server.requests) == 3


def test_environment_variables_and_secret_redaction(
    account: Account, project: dict[str, Any], api_server: FakeServer
) -> None:
    api_server.add(
        "api.example.com",
        "GET",
        "/v1/users",
        lambda r: httpx.Response(200, json={"echo": r.url.params.get("key")}),
    )
    env = account.environment(
        project,
        [
            {"name": "baseUrl", "value": URL},
            {"name": "apiKey", "value": "sk-live-abcdef123456", "secret": True},
        ],
    )
    result = account.execute(
        project,
        url="{{baseUrl}}/v1/users",
        query=[{"key": "key", "value": "{{apiKey}}"}, {"key": "who", "value": "{{missing}}"}],
        environment_id=env["id"],
    )
    assert api_server.last.url.params["key"] == "sk-live-abcdef123456"
    dumped = json.dumps(result)
    assert "sk-live-abcdef123456" not in dumped  # echoed secret is redacted in the response too
    assert any("missing" in w for w in result["warnings"])
    history = account.get(account.p(project, f"/history/{result['history_id']}")).json()
    assert "sk-live-abcdef123456" not in json.dumps(history)


def test_forbidden_headers_are_rejected(
    account: Account, project: dict[str, Any], api_server: FakeServer
) -> None:
    for name in ("Host", "Content-Length", "Transfer-Encoding", "Proxy-Authorization"):
        result = account.execute(project, url=f"{URL}/x", headers=[{"key": name, "value": "v"}])
        assert result["error"]["type"] == "invalid_request", name
    bad = account.execute(project, url=f"{URL}/x", headers=[{"key": "X-A", "value": "a\r\nInjected: 1"}])
    assert "line break" in bad["error"]["message"]
    assert api_server.requests == []


def test_history_list_detail_and_clear(
    account: Account, project: dict[str, Any], api_server: FakeServer
) -> None:
    api_server.add(
        "api.example.com", "GET", "/h", httpx.Response(200, json={"n": 1}, headers={"Set-Cookie": "sid=abc"})
    )
    first = account.execute(project, url=f"{URL}/h", headers=[{"key": "Cookie", "value": "sid=private"}])
    account.execute(project, url=f"{URL}/h")
    listing = account.get(account.p(project, "/history")).json()
    assert listing["total"] == 2
    assert {"method", "url", "status_code", "duration_ms", "size_bytes"} <= set(listing["items"][0])
    detail = account.get(account.p(project, f"/history/{first['history_id']}")).json()
    assert ["Cookie", "[REDACTED]"] in detail["request"]["headers"]
    assert ["set-cookie", "[REDACTED]"] in detail["response"]["headers"]
    assert account.delete(account.p(project, "/history")).status_code == 204
    assert account.get(account.p(project, "/history")).json()["total"] == 0


def test_history_is_pruned(
    account: Account, project: dict[str, Any], api_server: FakeServer, settings_env: Any
) -> None:
    settings_env(HISTORY_MAX_ENTRIES="10")
    api_server.add("api.example.com", "GET", "/p", httpx.Response(204))
    for _ in range(13):
        account.execute(project, url=f"{URL}/p")
    assert account.get(account.p(project, "/history")).json()["total"] == 10


def test_saved_request_keeps_masked_credentials(
    account: Account, project: dict[str, Any], api_server: FakeServer
) -> None:
    api_server.add("api.example.com", "GET", "/me", echo)
    coll = account.post(account.p(project, "/collections"), json={"name": "Main"}).json()
    request = {"method": "GET", "url": f"{URL}/me", "auth": {"type": "bearer", "token": "saved-token-xyz"}}
    saved = account.post(
        account.p(project, "/requests"), json={"name": "Me", "collection_id": coll["id"], "request": request}
    ).json()
    assert saved["request"]["auth"]["token"] == "********"
    # The UI sends the masked value back; the engine uses the stored secret.
    result = account.execute(project, saved_request_id=saved["id"], **saved["request"])
    assert api_server.last.headers["authorization"] == "Bearer saved-token-xyz"
    assert result["status_code"] == 200
    # Editing other fields keeps the stored token.
    patched = account.patch(
        account.p(project, f"/requests/{saved['id']}"),
        json={"request": {**saved["request"], "url": f"{URL}/me?x=1"}},
    ).json()
    assert patched["request"]["auth"]["token"] == "********"
    account.execute(project, saved_request_id=saved["id"], **patched["request"])
    assert api_server.last.headers["authorization"] == "Bearer saved-token-xyz"


def test_request_body_limit(
    account: Account, project: dict[str, Any], api_server: FakeServer, settings_env: Any
) -> None:
    settings_env(MAX_REQUEST_BODY_BYTES="2048")
    r = account.post(
        account.p(project, "/execute"),
        json={"request": {"method": "POST", "url": f"{URL}/x", "body": {"mode": "text", "raw": "y" * 5000}}},
    )
    assert r.status_code == 413
    assert api_server.requests == []


def test_rate_limit_per_user(
    account: Account, project: dict[str, Any], api_server: FakeServer, settings_env: Any
) -> None:
    settings_env(REQUESTS_PER_MINUTE_PER_USER="3")
    api_server.add("api.example.com", "GET", "/r", httpx.Response(204))
    for _ in range(3):
        account.execute(project, url=f"{URL}/r")
    r = account.post(account.p(project, "/execute"), json={"request": {"url": f"{URL}/r"}})
    assert r.status_code == 429
    assert "Retry-After" in r.headers
