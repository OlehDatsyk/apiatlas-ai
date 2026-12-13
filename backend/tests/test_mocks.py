"""Mock API builder: route validation, the public runtime, in-process dispatch from the engine."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import PETSTORE_30, Account


@pytest.fixture
def mock(account: Account) -> dict[str, Any]:
    project = account.project()
    created = account.post(account.p(project, "/mocks"), json={"name": "Pets mock"}).json()
    created["project"] = project
    return created


def route(account: Account, mock: dict[str, Any], expect: int = 201, **fields: Any) -> dict[str, Any]:
    r = account.post(
        account.p(mock["project"], f"/mocks/{mock['id']}/routes"), json={"path": "/pets", **fields}
    )
    assert r.status_code == expect, r.text
    return dict(r.json())


def slug_path(mock: dict[str, Any], path: str) -> str:
    return f"/mock/{mock['slug']}{path}"


def test_mock_url_is_unguessable(mock: dict[str, Any]) -> None:
    assert len(mock["slug"]) >= 20
    assert mock["url"] == f"http://localhost:8000/mock/{mock['slug']}"


def test_public_runtime_serves_static_routes(
    client: TestClient, account: Account, mock: dict[str, Any]
) -> None:
    route(
        account,
        mock,
        method="GET",
        path="/pets",
        body=[{"id": 1, "name": "{{ 7*7 }}"}],
        headers=[{"key": "X-Mock-Version", "value": "1"}],
    )
    route(account, mock, method="GET", path="/pets/{id}", body={"id": "any"})
    route(account, mock, method="GET", path="/pets/special", body={"id": "special"})
    route(account, mock, method="DELETE", path="/pets/{id}", status_code=204)
    route(
        account,
        mock,
        method="GET",
        path="/hello",
        status_code=200,
        headers=[{"key": "Content-Type", "value": "text/plain"}],
        body="hi",
    )

    r = client.get(slug_path(mock, "/pets"))
    assert r.status_code == 200
    assert r.json() == [{"id": 1, "name": "{{ 7*7 }}"}]  # returned literally: nothing is evaluated
    assert r.headers["x-mock-version"] == "1"
    assert r.headers["content-security-policy"].startswith("default-src 'none'; sandbox")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert client.get(slug_path(mock, "/pets/42")).json() == {"id": "any"}
    assert client.get(slug_path(mock, "/pets/special")).json() == {"id": "special"}  # most specific wins
    d = client.delete(slug_path(mock, "/pets/1"))
    assert d.status_code == 204 and d.content == b""
    assert client.get(slug_path(mock, "/hello")).text == "hi"
    head = client.head(slug_path(mock, "/pets"))
    assert head.status_code == 200 and head.content == b""
    assert client.post(slug_path(mock, "/pets"), json={"x": 1}).status_code == 405
    assert client.get(slug_path(mock, "/nothing")).status_code == 404
    assert client.get("/mock/unknown-slug/pets").status_code == 404


def test_disable_and_rotate(client: TestClient, account: Account, mock: dict[str, Any]) -> None:
    route(account, mock, body={"ok": True})
    base = account.p(mock["project"], f"/mocks/{mock['id']}")
    account.patch(base, json={"enabled": False})
    assert client.get(slug_path(mock, "/pets")).status_code == 404
    account.patch(base, json={"enabled": True})
    rotated = account.post(f"{base}/rotate-url").json()
    assert rotated["slug"] != mock["slug"]
    assert client.get(slug_path(mock, "/pets")).status_code == 404
    assert client.get(f"/mock/{rotated['slug']}/pets").json() == {"ok": True}


@pytest.mark.parametrize(
    ("fields", "fragment"),
    [
        ({"path": "pets"}, "must start with"),
        ({"path": "/pets/<script>"}, "not a valid path segment"),
        ({"path": "/a//b"}, "not a valid path segment"),
        ({"method": "TRACE"}, "support"),
        ({"headers": [{"key": "Set-Cookie", "value": "sid=1"}]}, "cannot be set"),
        ({"headers": [{"key": "Content-Security-Policy", "value": "x"}]}, "cannot be set"),
        ({"headers": [{"key": "Access-Control-Allow-Origin", "value": "*"}]}, "cannot be set"),
        ({"headers": [{"key": "Location", "value": "https://evil.example"}]}, "cannot be set"),
        ({"headers": [{"key": "Content-Type", "value": "text/html"}]}, "Content-Type must be"),
        ({"headers": [{"key": "X-Bad", "value": "a\r\nb"}]}, "not allowed"),
        ({"status_code": 204, "body": {"a": 1}}, "cannot have a body"),
        (
            {"schema": {"type": "object", "required": ["id"]}, "body": {"name": "x"}},
            "does not match the schema",
        ),
        ({"headers": [{"key": "Content-Type", "value": "text/plain"}], "body": {"a": 1}}, "must be a string"),
    ],
)
def test_route_validation(
    account: Account, mock: dict[str, Any], fields: dict[str, Any], fragment: str
) -> None:
    r = account.post(
        account.p(mock["project"], f"/mocks/{mock['id']}/routes"), json={"path": "/pets", **fields}
    )
    assert r.status_code == 422, r.text
    assert fragment in r.json()["detail"]


def test_body_size_and_route_limits(account: Account, mock: dict[str, Any], settings_env: Any) -> None:
    settings_env(MAX_MOCK_BODY_BYTES="1024", MAX_MOCK_ROUTES="2")
    assert (
        account.post(
            account.p(mock["project"], f"/mocks/{mock['id']}/routes"), json={"path": "/a", "body": "x" * 2000}
        ).status_code
        == 413
    )
    route(account, mock, path="/a")
    route(account, mock, path="/b")
    assert (
        account.post(
            account.p(mock["project"], f"/mocks/{mock['id']}/routes"), json={"path": "/c"}
        ).status_code
        == 409
    )


def test_update_and_delete_routes(client: TestClient, account: Account, mock: dict[str, Any]) -> None:
    created = route(account, mock, body={"v": 1})
    base = account.p(mock["project"], f"/mocks/{mock['id']}/routes/{created['id']}")
    updated = account.patch(base, json={"body": {"v": 2}, "status_code": 202}).json()
    assert updated["body"] == {"v": 2} and updated["status_code"] == 202
    assert client.get(slug_path(mock, "/pets")).status_code == 202
    assert account.patch(base, json={"enabled": False}).status_code == 200
    assert client.get(slug_path(mock, "/pets")).status_code == 404
    assert account.delete(base).status_code == 204


def test_engine_calls_own_mocks_in_process(account: Account, mock: dict[str, Any]) -> None:
    """Requests to this server's /mock/ URLs never go through the network (no transport is configured)."""
    route(account, mock, path="/pets", body=[{"id": 1}])
    env = account.post(account.p(mock["project"], f"/mocks/{mock['id']}/environment")).json()
    assert env["variables"][0] == {"name": "baseUrl", "value": mock["url"], "secret": False}
    result = account.execute(mock["project"], url="{{baseUrl}}/pets?x=1", environment_id=env["id"])
    assert result["mocked"] is True
    assert result["status_code"] == 200 and result["json_valid"]
    missing = account.execute(mock["project"], url="http://localhost:8000/mock/not-a-mock/pets")
    assert missing["error"]["type"] == "not_found"


def test_route_from_endpoint_example(account: Account, mock: dict[str, Any], client: TestClient) -> None:
    project = mock["project"]
    account.import_spec(project, PETSTORE_30)
    get_pet = account.get(account.p(project, "/endpoints"), params={"q": "getPet"}).json()["items"][0]
    created = account.post(
        account.p(project, f"/mocks/{mock['id']}/routes/from-endpoint"), json={"endpoint_id": get_pet["id"]}
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["path"] == "/pets/{petId}" and body["status_code"] == 200
    assert body["body"]["id"] == 7 and body["body"]["name"] == "Rex"  # from the schema examples
    assert any("schema" in n for n in body["notes"])
    assert client.get(slug_path(mock, "/pets/3")).json()["name"] == "Rex"
    not_found = account.post(
        account.p(project, f"/mocks/{mock['id']}/routes/from-endpoint"),
        json={"endpoint_id": get_pet["id"], "status": "404"},
    ).json()
    assert not_found["status_code"] == 404 and not_found["body"] is None
    missing = account.post(
        account.p(project, f"/mocks/{mock['id']}/routes/from-endpoint"),
        json={"endpoint_id": get_pet["id"], "status": "418"},
    )
    assert missing.status_code == 422


def test_mock_runtime_is_rate_limited(
    client: TestClient, account: Account, mock: dict[str, Any], settings_env: Any
) -> None:
    settings_env(MOCK_REQUESTS_PER_MINUTE="3")
    route(account, mock, body={})
    codes = [client.get(slug_path(mock, "/pets")).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]


def test_mock_request_bodies_are_limited(client: TestClient, mock: dict[str, Any]) -> None:
    r = client.post(
        slug_path(mock, "/pets"), content=b"x" * 100_000, headers={"Content-Type": "application/json"}
    )
    assert r.status_code == 413
