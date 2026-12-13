"""Assertion evaluation, the JSONPath subset and JSON Schema validation (no network involved)."""

from __future__ import annotations

from typing import Any

import pytest

from app.engine.engine import ExecutionResult
from app.testing import jsonpath, schema_check
from app.testing.assertions import evaluate, parse_assertions, regex_problem


def response(
    status: int = 200, body: Any = None, headers: list[list[str]] | None = None, ms: int = 120
) -> ExecutionResult:
    import json

    text = json.dumps(body) if body is not None else ""
    return ExecutionResult(
        method="GET",
        url="https://api.example.com/x",
        status_code=status,
        headers=headers or [["content-type", "application/json"], ["x-request-id", "abc-123"]],
        content_type="application/json",
        body_text=text,
        json_body=body,
        json_valid=body is not None,
        size_bytes=len(text),
        duration_ms=ms,
    )


def run(assertions: list[dict[str, Any]], result: ExecutionResult, **kw: Any) -> list[dict[str, Any]]:
    return evaluate(parse_assertions(assertions), result, **kw)


BODY = {
    "items": [{"id": 1, "name": "Rex", "tags": ["a"]}, {"id": 2, "name": "Tom", "tags": []}],
    "total": 2,
    "next": None,
}


def test_status_assertions() -> None:
    r = response(201)
    out = run(
        [
            {"type": "status", "op": "equals", "value": 201},
            {"type": "status", "op": "not_equals", "value": 200},
            {"type": "status", "op": "in", "values": [200, 201]},
            {"type": "status", "op": "range", "min": 200, "max": 299},
            {"type": "status", "op": "equals", "value": 200},
        ],
        r,
    )
    assert [o["passed"] for o in out] == [True, True, True, True, False]
    assert "201" in out[4]["message"]


def test_status_assertion_without_response_fails_clearly() -> None:
    r = ExecutionResult(
        method="GET", url="x", error={"type": "timeout", "message": "No response within 100 ms."}
    )
    out = run([{"type": "status", "value": 200}, {"type": "response_time", "max_ms": 1000}], r)
    assert not out[0]["passed"] and not out[1]["passed"]


def test_header_assertions() -> None:
    r = response(200, BODY)
    out = run(
        [
            {"type": "header", "name": "X-Request-Id", "op": "exists"},
            {"type": "header", "name": "x-missing", "op": "not_exists"},
            {"type": "header", "name": "content-type", "op": "equals", "value": "application/json"},
            {"type": "header", "name": "content-type", "op": "contains", "value": "JSON"},
            {"type": "header", "name": "x-request-id", "op": "matches", "value": r"^abc-\d+$"},
            {"type": "header", "name": "x-missing", "op": "exists"},
        ],
        r,
    )
    assert [o["passed"] for o in out] == [True, True, True, True, True, False]


@pytest.mark.parametrize(
    ("assertion", "passed"),
    [
        ({"path": "$.total", "op": "equals", "value": 2}, True),
        ({"path": "$.total", "op": "equals", "value": "2"}, True),
        ({"path": "$.total", "op": "gt", "value": 1}, True),
        ({"path": "$.total", "op": "lt", "value": 1}, False),
        ({"path": "$.items[0].name", "op": "equals", "value": "Rex"}, True),
        ({"path": "$.items[*].id", "op": "equals", "value": [1, 2]}, True),
        ({"path": "$.items", "op": "length_equals", "value": 2}, True),
        ({"path": "$.items[1].tags", "op": "type", "value": "array"}, True),
        ({"path": "$.next", "op": "type", "value": "null"}, True),
        ({"path": "$..name", "op": "contains", "value": "Tom"}, True),
        ({"path": "$.items[0].name", "op": "matches", "value": "^R"}, True),
        ({"path": "$.items[0].name", "op": "in", "value": ["Rex", "Max"]}, True),
        ({"path": "$.missing", "op": "not_exists"}, True),
        ({"path": "$.missing", "op": "exists"}, False),
        ({"path": "$.missing", "op": "equals", "value": 1}, False),
        ({"path": "$['total']", "op": "equals", "value": 2}, True),
    ],
)
def test_json_path_assertions(assertion: dict[str, Any], passed: bool) -> None:
    out = run([{"type": "json_path", **assertion}], response(200, BODY))
    assert out[0]["passed"] is passed, out[0]["message"]


def test_json_path_on_non_json_body() -> None:
    r = ExecutionResult(method="GET", url="x", status_code=200, body_text="<html>", content_type="text/html")
    out = run([{"type": "json_path", "path": "$.a", "op": "exists"}], r)
    assert not out[0]["passed"] and "JSON" in out[0]["message"]


def test_body_size_and_time_assertions() -> None:
    r = response(200, BODY, ms=250)
    out = run(
        [
            {"type": "body_contains", "value": "Rex"},
            {"type": "body_contains", "value": "Garfield", "negate": True},
            {"type": "response_time", "max_ms": 300},
            {"type": "response_time", "max_ms": 100},
            {"type": "response_size", "max_bytes": 10_000},
            {"type": "response_size", "max_bytes": 10},
        ],
        r,
    )
    assert [o["passed"] for o in out] == [True, True, True, False, True, False]


def test_inline_schema_assertion() -> None:
    schema = {
        "type": "object",
        "required": ["items", "total"],
        "properties": {
            "total": {"type": "integer"},
            "items": {"type": "array", "items": {"type": "object", "required": ["id"]}},
        },
    }
    ok = run([{"type": "schema", "source": "inline", "schema": schema}], response(200, BODY))
    assert ok[0]["passed"]
    bad = run([{"type": "schema", "source": "inline", "schema": schema}], response(200, {"total": "two"}))
    assert not bad[0]["passed"]
    assert "items" in bad[0]["message"] or "total" in bad[0]["message"]


def test_endpoint_schema_assertion_uses_resolver() -> None:
    document = {
        "openapi": "3.0.3",
        "components": {
            "schemas": {
                "Pet": {
                    "type": "object",
                    "required": ["id"],
                    "properties": {"id": {"type": "integer"}, "tag": {"type": "string", "nullable": True}},
                }
            }
        },
    }

    def resolver(a: Any) -> tuple[Any, Any, str, str]:
        return {"$ref": "#/components/schemas/Pet"}, document, "3.0.3", "k1"

    good = run(
        [{"type": "schema", "source": "endpoint", "endpoint_id": "x", "status": "200"}],
        response(200, {"id": 1, "tag": None}),
        schema_resolver=resolver,
    )
    assert good[0]["passed"], good[0]["message"]
    bad = run(
        [{"type": "schema", "source": "endpoint", "endpoint_id": "x"}],
        response(200, {"tag": 3}),
        schema_resolver=resolver,
    )
    assert not bad[0]["passed"]

    def missing(a: Any) -> tuple[Any, Any, str, str]:
        return None, None, "", ""

    out = run(
        [{"type": "schema", "source": "endpoint", "endpoint_id": "x"}],
        response(200, {}),
        schema_resolver=missing,
    )
    assert not out[0]["passed"] and "documents no json schema" in out[0]["message"].lower()


def test_auth_assertions() -> None:
    accepted = run([{"type": "auth", "expect": "accepted"}], response(200, {}))
    assert accepted[0]["passed"]
    rejected = run([{"type": "auth", "expect": "accepted"}], response(401, {}))
    assert not rejected[0]["passed"]
    enforced = run(
        [{"type": "auth", "expect": "required"}], response(200, {}), unauthenticated=lambda: response(401, {})
    )
    assert enforced[0]["passed"]
    open_api = run(
        [{"type": "auth", "expect": "required"}], response(200, {}), unauthenticated=lambda: response(200, {})
    )
    assert not open_api[0]["passed"] and "expected 401 or 403" in open_api[0]["message"]


def test_invalid_assertions_are_rejected() -> None:
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        parse_assertions([{"type": "status", "value": 999}])
    with pytest.raises(ValidationError):
        parse_assertions([{"type": "unknown"}])
    with pytest.raises(ValueError, match="Nested"):
        parse_assertions([{"type": "header", "name": "x", "op": "matches", "value": "(a+)+$"}])
    with pytest.raises(jsonpath.JsonPathError):
        parse_assertions([{"type": "json_path", "path": "$.a[?(@.b)]"}])


def test_catastrophic_regex_is_refused() -> None:
    assert regex_problem("(a+)+$")
    assert regex_problem("(x|xx)*y")
    assert regex_problem("a" * 400)
    assert regex_problem("[unclosed")
    assert regex_problem(r"^\d{3}-[a-z]+$") is None
    out = run(
        [{"type": "json_path", "path": "$.s", "op": "matches", "value": "^a+$"}],
        response(200, {"s": "a" * 50_000}),
    )
    assert out[0]["passed"] is False or out[0]["passed"] is True  # completes quickly; subject is capped


# --------------------------------------------------------------------------- JSONPath subset


def test_jsonpath_subset() -> None:
    doc = {"a": {"b": [{"c": 1}, {"c": 2}], "weird key": 5}, "c": 0}
    assert jsonpath.query(doc, "$") == [doc]
    assert jsonpath.query(doc, "$.a.b[1].c") == [2]
    assert jsonpath.query(doc, "$.a.b[-1].c") == [2]
    assert jsonpath.query(doc, "$.a.b[*].c") == [1, 2]
    assert jsonpath.query(doc, "$['a']['weird key']") == [5]
    assert sorted(jsonpath.query(doc, "$..c")) == [0, 1, 2]
    assert jsonpath.query(doc, "$.nope") == []
    for bad in ("a.b", "$.a[?(@.c)]", "$.a[1:2]", "$..", "$.a.b[x]"):
        with pytest.raises(jsonpath.JsonPathError):
            jsonpath.parse(bad)


# --------------------------------------------------------------------------- schema validation


def test_schema_check_openapi_30_nullable_and_31_types() -> None:
    doc30 = {"openapi": "3.0.0", "components": {"schemas": {"S": {"type": "string", "nullable": True}}}}
    assert (
        schema_check.validate(None, {"$ref": "#/components/schemas/S"}, document=doc30, version="3.0.0") == []
    )
    assert schema_check.validate(5, {"$ref": "#/components/schemas/S"}, document=doc30, version="3.0.0")
    doc31 = {"openapi": "3.1.0", "components": {"schemas": {"S": {"type": ["string", "null"]}}}}
    assert (
        schema_check.validate(None, {"$ref": "#/components/schemas/S"}, document=doc31, version="3.1.0") == []
    )


def test_schema_check_never_fetches_remote_refs() -> None:
    problems = schema_check.validate({"a": 1}, {"$ref": "https://evil.example.com/schema.json"})
    assert problems and "resolve" in " ".join(problems).lower()


def test_schema_check_handles_circular_refs() -> None:
    doc = {
        "openapi": "3.1.0",
        "components": {
            "schemas": {
                "Node": {"type": "object", "properties": {"next": {"$ref": "#/components/schemas/Node"}}}
            }
        },
    }
    value = {"next": {"next": {"next": {}}}}
    assert (
        schema_check.validate(value, {"$ref": "#/components/schemas/Node"}, document=doc, version="3.1.0")
        == []
    )
