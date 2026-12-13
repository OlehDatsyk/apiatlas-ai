"""Saved API tests, suites, runs and their history (against fake upstream servers)."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from tests.conftest import PETSTORE_30, Account, FakeServer

URL = "https://api.example.com/v1"


def pets_server(api_server: FakeServer) -> None:
    def list_pets(request: httpx.Request) -> httpx.Response:
        if request.headers.get("authorization") != "Bearer good-token":
            return httpx.Response(401, json={"message": "no"})
        return httpx.Response(200, json=[{"id": 1, "name": "Rex"}], headers={"X-Total": "1"})

    api_server.add("api.example.com", "GET", "/v1/pets", list_pets)
    api_server.add("api.example.com", "GET", "/v1/broken", httpx.Response(200, json=[{"name": 5}]))


@pytest.fixture
def setup(account: Account, api_server: FakeServer) -> dict[str, Any]:
    pets_server(api_server)
    project = account.project()
    spec = account.import_spec(project, PETSTORE_30)
    endpoint = account.get(account.p(project, "/endpoints"), params={"q": "listPets"}).json()["items"][0]
    env = account.environment(
        project, [{"name": "baseUrl", "value": URL}, {"name": "token", "value": "good-token", "secret": True}]
    )
    return {"project": project, "spec": spec, "endpoint": endpoint, "env": env}


def make_test(account: Account, project: dict[str, Any], expect: int = 201, **fields: Any) -> dict[str, Any]:
    body = {
        "name": "List pets",
        "request": {
            "method": "GET",
            "url": "{{baseUrl}}/pets",
            "auth": {"type": "bearer", "token": "{{token}}"},
        },
        "assertions": [{"type": "status", "value": 200}],
        **fields,
    }
    r = account.post(account.p(project, "/tests"), json=body)
    assert r.status_code == expect, r.text
    return dict(r.json())


def test_run_single_test_with_all_assertion_types(account: Account, setup: dict[str, Any]) -> None:
    project, endpoint = setup["project"], setup["endpoint"]
    test = make_test(
        account,
        project,
        endpoint_id=endpoint["id"],
        assertions=[
            {"type": "status", "value": 200},
            {"type": "header", "name": "x-total", "op": "equals", "value": "1"},
            {"type": "json_path", "path": "$[0].name", "op": "equals", "value": "Rex"},
            {"type": "schema", "source": "endpoint", "endpoint_id": endpoint["id"], "status": "200"},
            {"type": "response_time", "max_ms": 10_000},
            {"type": "response_size", "max_bytes": 100_000},
            {"type": "auth", "expect": "required"},
            {"type": "auth", "expect": "accepted"},
        ],
    )
    run = account.post(
        account.p(project, f"/tests/{test['id']}/run"), json={"environment_id": setup["env"]["id"]}
    ).json()
    assert run["status"] == "passed", run
    result = run["results"][0]
    assert result["status"] == "passed" and len(result["assertion_results"]) == 8
    assert all(a["passed"] for a in result["assertion_results"])
    # The run is recorded in the request history, with secrets redacted.
    history = account.get(account.p(project, f"/history/{result['history_id']}")).json()
    assert history["source"] == "test"
    assert "good-token" not in str(history)
    assert account.get(account.p(project, f"/tests/{test['id']}")).json()["last_status"] == "passed"


def test_failures_are_explained(account: Account, setup: dict[str, Any]) -> None:
    project, endpoint = setup["project"], setup["endpoint"]
    test = make_test(
        account, project,
        request={"method": "GET", "url": "{{baseUrl}}/broken"},
        assertions=[{"type": "status", "value": 201}, {"type": "schema", "source": "endpoint", "endpoint_id": endpoint["id"]}],
    )  # fmt: skip
    run = account.post(
        account.p(project, f"/tests/{test['id']}/run"), json={"environment_id": setup["env"]["id"]}
    ).json()
    assert run["status"] == "failed" and run["failed"] == 1
    messages = [a["message"] for a in run["results"][0]["assertion_results"]]
    assert "201" in messages[0] and "200" in messages[0]
    assert "does not match the schema" in messages[1]


def test_network_errors_mark_the_result_as_error(account: Account, setup: dict[str, Any]) -> None:
    test = make_test(account, setup["project"], request={"method": "GET", "url": "http://10.0.0.1/admin"})
    run = account.post(account.p(setup["project"], f"/tests/{test['id']}/run"), json={}).json()
    assert run["status"] == "error"
    assert "private" in run["results"][0]["error"]


def test_invalid_tests_are_rejected(account: Account, setup: dict[str, Any]) -> None:
    project = setup["project"]
    make_test(account, project, expect=422, assertions=[{"type": "status", "value": 42}])
    make_test(
        account, project, expect=422, assertions=[{"type": "json_path", "path": "items", "op": "exists"}]
    )
    make_test(
        account,
        project,
        expect=422,
        assertions=[{"type": "header", "name": "x", "op": "matches", "value": "(a*)*b"}],
    )
    make_test(account, project, expect=404, endpoint_id="00000000-0000-0000-0000-000000000000")


def test_suites_runs_and_run_history(account: Account, setup: dict[str, Any]) -> None:
    project, env = setup["project"], setup["env"]
    ok = make_test(account, project, name="ok")
    unauth = make_test(
        account,
        project,
        name="unauthenticated",
        request={"method": "GET", "url": "{{baseUrl}}/pets"},
        assertions=[{"type": "status", "value": 401}],
    )
    suite = account.post(
        account.p(project, "/suites"), json={"name": "Smoke", "test_ids": [ok["id"], unauth["id"]]}
    ).json()
    assert suite["test_ids"] == [ok["id"], unauth["id"]]
    run = account.post(
        account.p(project, f"/suites/{suite['id']}/run"), json={"environment_id": env["id"]}
    ).json()
    assert run["status"] == "passed" and run["total"] == 2 and run["passed"] == 2
    assert run["suite_id"] == suite["id"]

    adhoc = account.post(
        account.p(project, "/runs"), json={"test_ids": [ok["id"]], "name": "Just one"}
    ).json()
    assert adhoc["status"] == "error"  # no environment: {{baseUrl}} is unresolved, so nothing could be sent
    assert "http://" in adhoc["results"][0]["error"]
    runs = account.get(account.p(project, "/runs")).json()
    assert runs["total"] == 2
    assert account.get(account.p(project, "/runs"), params={"suite_id": suite["id"]}).json()["total"] == 1
    detail = account.get(account.p(project, f"/runs/{run['id']}")).json()
    assert [r["test_name"] for r in detail["results"]] == ["ok", "unauthenticated"]

    # Suites only accept tests of the same project.
    other = account.project("Other")
    r = account.post(account.p(other, "/suites"), json={"name": "Bad", "test_ids": [ok["id"]]})
    assert r.status_code == 422
    # Deleting a test keeps its past results.
    assert account.delete(account.p(project, f"/tests/{ok['id']}")).status_code == 204
    detail = account.get(account.p(project, f"/runs/{run['id']}")).json()
    assert detail["results"][0]["test_id"] is None and detail["results"][0]["test_name"] == "ok"


def test_run_limits(account: Account, setup: dict[str, Any], settings_env: Any) -> None:
    settings_env(MAX_TESTS_PER_RUN="2")
    project = setup["project"]
    ids = [make_test(account, project, name=f"t{i}")["id"] for i in range(3)]
    r = account.post(account.p(project, "/runs"), json={"test_ids": ids})
    assert r.status_code == 422 and "at most 2" in r.json()["detail"]
    r = account.post(account.p(project, "/runs"), json={"test_ids": ["00000000-0000-0000-0000-000000000000"]})
    assert r.status_code == 422


def test_run_deadline_skips_remaining_tests(
    account: Account, setup: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services import execution

    project = setup["project"]
    ids = [make_test(account, project, name=f"t{i}")["id"] for i in range(3)]
    from types import SimpleNamespace

    clock = iter([0.0, 0.0])  # run start, first test; afterwards the deadline has passed
    monkeypatch.setattr(execution, "time", SimpleNamespace(perf_counter=lambda: next(clock, 1000.0)))
    run = account.post(
        account.p(project, "/runs"), json={"test_ids": ids, "environment_id": setup["env"]["id"]}
    ).json()
    assert run["skipped"] == 2 and run["status"] == "error"
    assert "limit" in run["results"][2]["error"]


def test_bulk_create_and_update(account: Account, setup: dict[str, Any]) -> None:
    project = setup["project"]
    request = {"method": "GET", "url": "{{baseUrl}}/pets"}
    created = account.post(
        account.p(project, "/tests/bulk"),
        json={
            "tests": [
                {"name": "a", "request": request, "source": "rules"},
                {"name": "b", "request": request, "source": "ai"},
            ]
        },
    ).json()
    assert [t["source"] for t in created] == ["rules", "ai"]
    patched = account.patch(
        account.p(project, f"/tests/{created[0]['id']}"),
        json={"name": "renamed", "assertions": [{"type": "status", "value": 204}]},
    ).json()
    assert patched["name"] == "renamed" and patched["assertions"][0]["value"] == 204
    bad = account.post(
        account.p(project, "/tests/bulk"),
        json={
            "tests": [
                {"name": "ok", "request": request},
                {"name": "bad", "request": request, "assertions": [{"type": "nope"}]},
            ]
        },
    )
    assert bad.status_code == 422
    assert len(account.get(account.p(project, "/tests")).json()) == 2  # all or nothing
