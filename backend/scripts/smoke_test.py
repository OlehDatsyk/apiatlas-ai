"""End-to-end smoke test against a running APIAtlas AI server (Docker, Render or local).

    python backend/scripts/smoke_test.py http://127.0.0.1:8100

It creates two throwaway accounts and checks, through the public API only:
health and readiness, the web UI, OpenAPI import, a mock API (in-process and over real HTTP),
sending a request, the network policy (cloud metadata and loopback are refused), a test run,
history, the rule-based assistant, and that one workspace cannot read another's project.

Every request goes to the server under test; nothing is sent to third-party services.
Needs only httpx.
"""

from __future__ import annotations

import json
import secrets
import sys
from typing import Any

import httpx

SPEC = {
    "openapi": "3.0.3",
    "info": {"title": "Smoke Pets", "version": "1.0.0"},
    "servers": [{"url": "https://pets.invalid/v1"}],
    "paths": {
        "/pets/{petId}": {
            "get": {
                "operationId": "getPet",
                "summary": "Get a pet",
                "parameters": [
                    {"name": "petId", "in": "path", "required": True, "schema": {"type": "integer"}}
                ],
                "responses": {
                    "200": {
                        "description": "The pet",
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["id", "name"],
                                    "properties": {"id": {"type": "integer"}, "name": {"type": "string"}},
                                },
                                "example": {"id": 7, "name": "Rex"},
                            }
                        },
                    },
                    "404": {"description": "Not found"},
                },
            }
        }
    },
}


class Smoke:
    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/")
        self.http = httpx.Client(base_url=self.base, timeout=60, follow_redirects=False)
        self.passed = 0

    def check(self, label: str, ok: bool, detail: Any = "") -> None:
        if not ok:
            print(f"FAIL  {label}  {detail}")
            sys.exit(1)
        self.passed += 1
        print(f"ok    {label}")

    def account(self) -> dict[str, Any]:
        email = f"smoke-{secrets.token_hex(4)}@example.com"
        r = self.http.post(
            "/api/auth/register",
            json={
                "email": email,
                "password": "Smoke-" + secrets.token_urlsafe(12),
                "full_name": "Smoke Test",
            },
        )
        self.check(f"register {email}", r.status_code == 201, r.text)
        token = r.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        workspaces = self.http.get("/api/workspaces", headers=headers).json()
        return {"headers": headers, "ws": f"/api/workspaces/{workspaces[0]['id']}"}

    def call(self, acc: dict[str, Any], method: str, path: str, **kw: Any) -> httpx.Response:
        return self.http.request(method, acc["ws"] + path, headers=acc["headers"], **kw)


def main() -> None:
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(2)
    s = Smoke(sys.argv[1])

    r = s.http.get("/api/health")
    s.check("GET /api/health", r.status_code == 200, r.text)
    ready = s.http.get("/api/health/ready").json()
    s.check("database ready and migrated", ready.get("status") == "ok", ready)
    r = s.http.get("/")
    s.check("web UI served", r.status_code == 200 and '<div id="root">' in r.text, r.status_code)
    r = s.http.get("/app/projects")
    s.check("client-side routes fall back to the UI", r.status_code == 200, r.status_code)
    r = s.http.get("/api/meta")
    s.check("meta lists OpenAPI versions", r.json().get("openapi_versions") == ["2.0", "3.0.x", "3.1.x"])
    r = s.http.get("/api/workspaces")
    s.check("API requires authentication", r.status_code == 401, r.status_code)

    alice = s.account()
    project = s.call(alice, "POST", "/projects", json={"name": "Smoke project"}).json()
    p = f"/projects/{project['id']}"

    r = s.call(alice, "POST", f"{p}/specs", json={"content": json.dumps(SPEC)})
    s.check("import OpenAPI 3.0.3 spec", r.status_code == 201, r.text)
    spec = r.json()
    endpoints = s.call(alice, "GET", f"{p}/endpoints").json()
    items = endpoints["items"] if isinstance(endpoints, dict) else endpoints
    s.check("endpoint extracted", len(items) == 1 and items[0]["path"] == "/pets/{petId}", endpoints)
    r = s.call(alice, "GET", f"{p}/specs/{spec['id']}/original")
    s.check("original document preserved", r.status_code == 200 and "Smoke Pets" in r.text)

    mock = s.call(alice, "POST", f"{p}/mocks", json={"name": "Smoke mock"}).json()
    r = s.call(
        alice, "POST", f"{p}/mocks/{mock['id']}/routes/from-endpoint", json={"endpoint_id": items[0]["id"]}
    )
    s.check("mock route from documented example", r.status_code == 201, r.text)
    url = f"{mock['url']}/pets/7"

    r = s.call(alice, "POST", f"{p}/execute", json={"request": {"method": "GET", "url": url}})
    result = r.json()
    s.check(
        "request to the mock (in-process)",
        r.status_code == 200 and result["status_code"] == 200 and result.get("mocked") is True,
        result,
    )
    r = s.http.get(f"/mock/{mock['slug']}/pets/7")
    s.check("mock answers over HTTP", r.status_code == 200 and r.json() == {"id": 7, "name": "Rex"}, r.text)

    for target in ("http://169.254.169.254/latest/meta-data/", "http://127.0.0.1:8000/api/health"):
        r = s.call(alice, "POST", f"{p}/execute", json={"request": {"method": "GET", "url": target}})
        err = r.json().get("error") or {}
        s.check(f"blocked: {target}", r.status_code == 200 and err.get("type") == "blocked", r.text)

    test = s.call(
        alice,
        "POST",
        f"{p}/tests",
        json={
            "name": "Get pet 7",
            "request": {"method": "GET", "url": url},
            "assertions": [
                {"type": "status", "value": 200},
                {"type": "json_path", "path": "$.name", "operator": "equals", "value": "Rex"},
            ],
        },
    )
    s.check("create test", test.status_code == 201, test.text)
    run = s.call(alice, "POST", f"{p}/runs", json={"test_ids": [test.json()["id"]]})
    s.check("test run passes", run.status_code in (200, 201) and run.json()["status"] == "passed", run.text)

    history = s.call(alice, "GET", f"{p}/history").json()
    entries = history["items"] if isinstance(history, dict) else history
    s.check("history recorded", len(entries) >= 3, len(entries))

    # use_ai=False: rule-based output only, so the smoke test never calls (or bills) an AI provider.
    r = s.call(
        alice, "POST", f"{p}/ai/explain_endpoint", json={"endpoint_id": items[0]["id"], "use_ai": False}
    )
    body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    s.check(
        "assistant answers with spec facts", r.status_code == 200 and bool(body.get("facts")), r.text[:300]
    )

    bob = s.account()
    r = s.http.get(f"{alice['ws']}{p}", headers=bob["headers"])
    s.check("other workspace cannot read the project", r.status_code in (403, 404), r.status_code)
    r = s.call(bob, "GET", f"{p}/specs")
    s.check("project id in another workspace is refused", r.status_code in (403, 404), r.status_code)

    print(f"\nAll {s.passed} smoke checks passed against {s.base}")


if __name__ == "__main__":
    main()
