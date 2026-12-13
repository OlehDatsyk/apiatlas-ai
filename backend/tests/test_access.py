"""Authentication, workspace isolation (IDOR), roles and project sharing."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx
from fastapi.testclient import TestClient

from tests.conftest import PETSTORE_30, STRONG_PASSWORD, Account, FakeServer, add_member, as_member


def test_register_login_refresh_logout(client: TestClient) -> None:
    r = client.post(
        "/api/auth/register",
        json={"email": "ann@example.com", "password": STRONG_PASSWORD, "full_name": "Ann"},
    )
    assert r.status_code == 201
    assert (
        client.post(
            "/api/auth/register", json={"email": "ANN@example.com", "password": STRONG_PASSWORD}
        ).status_code
        == 409
    )
    assert (
        client.post("/api/auth/register", json={"email": "b@example.com", "password": "short"}).status_code
        == 422
    )
    assert (
        client.post(
            "/api/auth/login", json={"email": "ann@example.com", "password": "Wrong-Password-1"}
        ).status_code
        == 401
    )
    login = client.post("/api/auth/login", json={"email": "ann@example.com", "password": STRONG_PASSWORD})
    assert login.status_code == 200
    assert "aa_refresh" in login.cookies or "aa_refresh" in client.cookies
    # The refresh endpoint needs the client header (CSRF defence for the cookie).
    assert client.post("/api/auth/refresh").status_code in (401, 403)
    refreshed = client.post("/api/auth/refresh", headers={"X-AA-Client": "web"})
    assert refreshed.status_code == 200 and refreshed.json()["access_token"]
    token = refreshed.json()["access_token"]
    assert (
        client.post(
            "/api/auth/logout", headers={"X-AA-Client": "web", "Authorization": f"Bearer {token}"}
        ).status_code
        == 204
    )
    assert client.post("/api/auth/refresh", headers={"X-AA-Client": "web"}).status_code == 401


def test_requests_without_token_are_rejected(client: TestClient) -> None:
    assert client.get("/api/workspaces").status_code == 401
    assert client.get("/api/workspaces", headers={"Authorization": "Bearer not-a-jwt"}).status_code == 401


def test_workspaces_are_isolated(make_account: Callable[..., Account], api_server: FakeServer) -> None:
    alice, mallory = make_account(), make_account()
    project = alice.project()
    spec = alice.import_spec(project, PETSTORE_30)
    env = alice.environment(project, [{"name": "token", "value": "alice-secret", "secret": True}])
    coll = alice.post(alice.p(project, "/collections"), json={"name": "C"}).json()
    req = alice.post(
        alice.p(project, "/requests"),
        json={"name": "R", "collection_id": coll["id"], "request": {"url": "https://api.example.com/"}},
    ).json()
    test = alice.post(
        alice.p(project, "/tests"), json={"name": "T", "request": {"url": "https://api.example.com/"}}
    ).json()
    mock = alice.post(alice.p(project, "/mocks"), json={"name": "M"}).json()
    endpoint = alice.get(alice.p(project, "/endpoints")).json()["items"][0]
    api_server.add("api.example.com", "GET", "/", httpx.Response(200))
    history = alice.execute(project, url="https://api.example.com/")

    # Mallory uses Alice's workspace id: not a member (the workspace is not even confirmed to exist).
    intruder = as_member(alice, mallory)
    assert intruder.get("/projects").status_code in (403, 404)
    assert intruder.get(f"/projects/{project['id']}/environments").status_code in (403, 404)
    # Mallory uses Alice's object ids inside her own workspace: nothing is found.
    p = f"/projects/{project['id']}"
    for path in (
        p,
        f"{p}/specs/{spec['id']}",
        f"{p}/environments/{env['id']}",
        f"{p}/requests/{req['id']}",
        f"{p}/tests/{test['id']}",
        f"{p}/mocks/{mock['id']}",
        f"{p}/endpoints/{endpoint['id']}",
        f"{p}/history/{history['history_id']}",
    ):
        assert mallory.get(path).status_code in (403, 404), path

    own = mallory.project()
    q = f"/projects/{own['id']}"
    # Alice's objects cannot be reached through Mallory's own project either.
    for path in (
        f"{q}/specs/{spec['id']}",
        f"{q}/environments/{env['id']}",
        f"{q}/requests/{req['id']}",
        f"{q}/tests/{test['id']}",
        f"{q}/mocks/{mock['id']}",
        f"{q}/endpoints/{endpoint['id']}",
        f"{q}/history/{history['history_id']}",
    ):
        assert mallory.get(path).status_code == 404, path
    # ...nor used by reference.
    assert (
        mallory.post(
            f"{q}/execute", json={"request": {"url": "https://api.example.com/"}, "environment_id": env["id"]}
        ).status_code
        == 404
    )
    assert (
        mallory.post(
            f"{q}/execute",
            json={"request": {"url": "https://api.example.com/"}, "saved_request_id": req["id"]},
        ).status_code
        == 404
    )
    assert (
        mallory.post(
            f"{q}/requests", json={"name": "x", "collection_id": coll["id"], "request": {}}
        ).status_code
        == 404
    )
    assert mallory.post(f"{q}/runs", json={"test_ids": [test["id"]]}).status_code == 422
    assert mallory.post(f"{q}/mocks/{mock['id']}/routes", json={"path": "/x"}).status_code == 404
    assert (
        mallory.post(
            f"{q}/ai/explain_endpoint", json={"endpoint_id": endpoint["id"], "use_ai": False}
        ).status_code
        == 422
    )


def test_roles(make_account: Callable[..., Account], api_server: FakeServer) -> None:
    owner, viewer, member = make_account(), make_account(), make_account()
    project = owner.project()
    add_member(owner, viewer, "viewer")
    add_member(owner, member, "member")
    v, m = as_member(owner, viewer), as_member(owner, member)
    api_server.add("api.example.com", "GET", "/", httpx.Response(200))

    # Viewers can read but not change or send.
    assert v.get("/projects").status_code == 200
    assert v.get(v.p(project, "/endpoints")).status_code == 200
    assert v.post("/projects", json={"name": "x"}).status_code == 403
    assert (
        v.post(v.p(project, "/execute"), json={"request": {"url": "https://api.example.com/"}}).status_code
        == 403
    )
    assert v.post(v.p(project, "/specs"), json={"content": "{}"}).status_code == 403
    assert v.post(v.p(project, "/environments"), json={"name": "e"}).status_code == 403
    assert v.post(v.p(project, "/ai/summarise_spec"), json={}).status_code == 403
    assert v.post("/members", json={"email": member.email}).status_code == 403
    # Members can work in projects but not manage people or other people's projects.
    assert m.execute(project, url="https://api.example.com/")["status_code"] == 200
    assert m.post("/members", json={"email": "x@example.com"}).status_code == 403
    assert m.patch(m.p(project, ""), json={"name": "Renamed"}).status_code == 403
    assert m.delete(m.p(project, "")).status_code == 403
    assert m.get("/audit").status_code == 403
    own = m.project("Member's")
    assert m.patch(f"/projects/{own['id']}", json={"name": "Mine"}).status_code == 200
    # The last owner cannot leave or be demoted.
    members = owner.get("/members").json()
    owner_membership = next(x for x in members if x["role"] == "owner")
    assert owner.patch(f"/members/{owner_membership['id']}", json={"role": "member"}).status_code == 409
    assert owner.delete(f"/members/{owner_membership['id']}").status_code == 409


def test_restricted_projects_and_sharing(make_account: Callable[..., Account]) -> None:
    owner, member = make_account(), make_account()
    add_member(owner, member, "member")
    m = as_member(owner, member)
    secret = owner.project("Secret", visibility="restricted")
    public = owner.project("Public")
    assert {p["name"] for p in m.get("/projects").json()} == {"Public"}
    assert m.get(m.p(secret, "")).status_code == 404
    assert m.get(m.p(secret, "/endpoints")).status_code == 404

    stranger = make_account()
    assert owner.post(owner.p(secret, "/shares"), json={"user_id": stranger.user_id}).status_code == 404
    shares = owner.post(owner.p(secret, "/shares"), json={"user_id": member.user_id})
    assert shares.status_code == 201
    assert m.get(m.p(secret, "")).status_code == 200
    assert m.post(m.p(secret, "/shares"), json={"user_id": member.user_id}).status_code == 403
    owner.delete(owner.p(secret, f"/shares/{shares.json()[0]['id']}"))
    assert m.get(m.p(secret, "")).status_code == 404
    assert m.get(m.p(public, "")).status_code == 200


def test_audit_log_records_actions_without_secrets(account: Account) -> None:
    project = account.project()
    account.environment(project, [{"name": "token", "value": "very-secret-value", "secret": True}])
    events = account.get("/audit").json()
    actions = [e["action"] for e in events["items"]]
    assert "project.created" in actions and "environment.created" in actions
    assert "very-secret-value" not in str(events)


def test_project_limits_and_validation(account: Account, settings_env: Any) -> None:
    settings_env(MAX_PROJECTS_PER_WORKSPACE="1")
    account.project()
    assert account.post("/projects", json={"name": "Two"}).status_code == 409
    assert account.post("/projects", json={"name": ""}).status_code == 422


def test_security_headers(client: TestClient) -> None:
    r = client.get("/api/health")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["cache-control"] == "no-store"
    ready = client.get("/api/health/ready")
    assert ready.status_code == 200 and ready.json()["checks"]["database"] == "ok"
    assert ready.json()["checks"]["migration"] == "0001"


def test_oversized_bodies_are_refused_early(account: Account) -> None:
    project = account.project()
    r = account.client.post(
        account.url(account.p(project, "/execute")),
        headers={**account.headers, "Content-Type": "application/json"},
        content=b'{"request": {"url": "' + b"a" * 4_000_000 + b'"}}',
    )
    assert r.status_code == 413
