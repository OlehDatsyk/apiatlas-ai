"""Test assertions: definitions (validated with Pydantic) and evaluation against an execution result.

Each result carries a clear message such as "Expected status 200 but got 404", plus the expected and actual
values, so a failure can be understood without re-running the request.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, TypeAdapter

from app.engine.engine import ExecutionResult
from app.testing import jsonpath, schema_check

Comparison = Literal[
    "equals", "not_equals", "contains", "not_contains", "matches", "exists", "not_exists",
    "gt", "gte", "lt", "lte", "type", "length_equals", "in",
]  # fmt: skip


class StatusAssertion(BaseModel):
    type: Literal["status"] = "status"
    op: Literal["equals", "not_equals", "in", "range"] = "equals"
    value: int | None = Field(default=200, ge=100, le=599)
    values: list[int] = Field(default_factory=list, max_length=20)
    min: int | None = Field(default=None, ge=100, le=599)
    max: int | None = Field(default=None, ge=100, le=599)


class HeaderAssertion(BaseModel):
    type: Literal["header"] = "header"
    name: str = Field(min_length=1, max_length=200)
    op: Literal["exists", "not_exists", "equals", "contains", "matches"] = "exists"
    value: str = Field(default="", max_length=2000)


class JsonPathAssertion(BaseModel):
    type: Literal["json_path"] = "json_path"
    path: str = Field(min_length=1, max_length=500)
    op: Comparison = "exists"
    value: Any = None


class BodyContainsAssertion(BaseModel):
    type: Literal["body_contains"] = "body_contains"
    value: str = Field(min_length=1, max_length=2000)
    negate: bool = False


class SchemaAssertion(BaseModel):
    type: Literal["schema"] = "schema"
    # "endpoint": the response schema documented for ``status`` of ``endpoint_id``; "inline": ``schema``.
    source: Literal["endpoint", "inline"] = "inline"
    endpoint_id: str | None = None
    status: str = Field(default="200", max_length=10)
    media_type: str | None = Field(default=None, max_length=200)
    schema_: dict[str, Any] | None = Field(default=None, alias="schema")

    model_config = {"populate_by_name": True}


class ResponseTimeAssertion(BaseModel):
    type: Literal["response_time"] = "response_time"
    max_ms: int = Field(ge=1, le=600_000)


class ResponseSizeAssertion(BaseModel):
    type: Literal["response_size"] = "response_size"
    max_bytes: int = Field(ge=0, le=1024 * 1024 * 1024)


class AuthAssertion(BaseModel):
    type: Literal["auth"] = "auth"
    # "accepted": the configured credentials are accepted (status is not 401/403).
    # "required": the same request WITHOUT credentials is rejected with 401/403.
    expect: Literal["accepted", "required"] = "accepted"


Assertion = Annotated[
    StatusAssertion
    | HeaderAssertion
    | JsonPathAssertion
    | BodyContainsAssertion
    | SchemaAssertion
    | ResponseTimeAssertion
    | ResponseSizeAssertion
    | AuthAssertion,
    Field(discriminator="type"),
]
ASSERTION_LIST = TypeAdapter(list[Assertion])
ASSERTION_TYPES = [
    {"type": "status", "label": "Status code"},
    {"type": "header", "label": "Response header"},
    {"type": "json_path", "label": "JSONPath value"},
    {"type": "body_contains", "label": "Body contains text"},
    {"type": "schema", "label": "JSON Schema"},
    {"type": "response_time", "label": "Response time"},
    {"type": "response_size", "label": "Response size"},
    {"type": "auth", "label": "Authentication"},
]


def parse_assertions(raw: list[dict[str, Any]]) -> list[Any]:
    items = list(ASSERTION_LIST.validate_python(raw))
    for item in items:
        pattern = None
        if isinstance(item, HeaderAssertion) and item.op == "matches":
            pattern = item.value
        elif isinstance(item, JsonPathAssertion):
            jsonpath.parse(item.path)
            if item.op == "matches":
                pattern = str(item.value)
        if pattern is not None:
            problem = regex_problem(pattern)
            if problem:
                raise ValueError(problem)
    return items


def dump_assertions(items: list[Any]) -> list[dict[str, Any]]:
    return [a.model_dump(by_alias=True, exclude_none=True) for a in items]


# --------------------------------------------------------------------------- evaluation

SchemaResolver = Callable[[SchemaAssertion], tuple[dict[str, Any] | None, dict[str, Any] | None, str, str]]
"""Returns (schema, document, version, cache_key) for an endpoint-sourced schema, or (None, ...) when missing."""


MAX_PATTERN = 300
MAX_REGEX_SUBJECT = 20_000
# Nested quantifiers such as (a+)+ or (a|aa)* can take exponential time (ReDoS).
_NESTED_QUANTIFIER = re.compile(
    r"\((?:[^()\\]|\\.)*[+*}](?:[^()\\]|\\.)*\)\s*[+*{]|\((?:[^()\\]|\\.)*\|(?:[^()\\]|\\.)*\)\s*[+*{]"
)


def regex_problem(pattern: str) -> str | None:
    if len(pattern) > MAX_PATTERN:
        return f"Patterns are limited to {MAX_PATTERN} characters."
    if _NESTED_QUANTIFIER.search(pattern):
        return "Nested or alternated repetition such as (a+)+ is not allowed (it can be extremely slow)."
    try:
        re.compile(pattern)
    except re.error as exc:
        return f"Invalid regular expression: {exc}"
    return None


def regex_search(pattern: str, text: str) -> bool:
    if regex_problem(pattern):
        return False
    return re.search(pattern, text[:MAX_REGEX_SUBJECT]) is not None


def _short(value: Any, limit: int = 200) -> str:
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    return text if len(text) <= limit else text[:limit] + "..."


def _type_name(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int | float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    return "object"


def _compare(op: str, actual: Any, expected: Any) -> bool:
    if op == "equals":
        return bool(
            actual == expected
            or (not isinstance(actual, str) and str(actual) == str(expected) and isinstance(expected, str))
        )
    if op == "not_equals":
        return not _compare("equals", actual, expected)
    if op == "contains":
        if isinstance(actual, list | dict):
            return expected in actual
        return str(expected) in str(actual)
    if op == "not_contains":
        return not _compare("contains", actual, expected)
    if op == "matches":
        return regex_search(str(expected), str(actual))
    if op == "type":
        return _type_name(actual) == str(expected)
    if op == "length_equals":
        return hasattr(actual, "__len__") and len(actual) == int(expected)
    if op == "in":
        return isinstance(expected, list) and actual in expected
    if op in ("gt", "gte", "lt", "lte"):
        try:
            a, e = float(actual), float(expected)
        except (TypeError, ValueError):
            return False
        return {"gt": a > e, "gte": a >= e, "lt": a < e, "lte": a <= e}[op]
    return False


def _result(
    index: int, a: Any, passed: bool, message: str, expected: Any = None, actual: Any = None
) -> dict[str, Any]:
    return {
        "index": index,
        "type": a.type,
        "passed": passed,
        "message": message,
        "expected": expected,
        "actual": actual,
    }


def evaluate(
    assertions: list[Any],
    result: ExecutionResult,
    *,
    schema_resolver: SchemaResolver | None = None,
    unauthenticated: Callable[[], ExecutionResult] | None = None,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for i, a in enumerate(assertions):
        try:
            out.append(_evaluate_one(i, a, result, schema_resolver, unauthenticated))
        except Exception as exc:  # an assertion must never break the run
            out.append(
                _result(i, a, False, f"The assertion could not be evaluated: {type(exc).__name__}: {exc}")
            )
    return out


def _evaluate_one(
    i: int,
    a: Any,
    result: ExecutionResult,
    schema_resolver: SchemaResolver | None,
    unauthenticated: Callable[[], ExecutionResult] | None,
) -> dict[str, Any]:
    status = result.status_code
    if (
        a.type in ("status", "header", "json_path", "body_contains", "schema", "response_size")
        and status is None
    ):
        return _result(i, a, False, "No response was received, so this assertion could not be checked.")

    if isinstance(a, StatusAssertion):
        if a.op == "equals":
            return _result(
                i,
                a,
                status == a.value,
                f"Expected status {a.value} but got {status}."
                if status != a.value
                else f"Status is {status}.",
                a.value,
                status,
            )
        if a.op == "not_equals":
            return _result(
                i,
                a,
                status != a.value,
                f"Status is {status}." if status != a.value else f"Status must not be {a.value}.",
                f"not {a.value}",
                status,
            )
        if a.op == "in":
            ok = status in a.values
            return _result(
                i, a, ok, f"Status {status} is {'one' if ok else 'not one'} of {a.values}.", a.values, status
            )
        low, high = a.min or 100, a.max or 599
        ok = status is not None and low <= status <= high
        return _result(
            i,
            a,
            ok,
            f"Status {status} is {'within' if ok else 'outside'} {low}-{high}.",
            f"{low}-{high}",
            status,
        )

    if isinstance(a, HeaderAssertion):
        actual_header = result.header(a.name)
        if a.op == "exists":
            return _result(
                i,
                a,
                actual_header is not None,
                f"Header {a.name} is {'present' if actual_header is not None else 'missing'}.",
                "present",
                actual_header,
            )
        if a.op == "not_exists":
            return _result(
                i,
                a,
                actual_header is None,
                f"Header {a.name} is {'absent' if actual_header is None else 'present'}.",
                "absent",
                actual_header,
            )
        if actual_header is None:
            return _result(i, a, False, f"Header {a.name} is missing.", a.value, None)
        if a.op == "equals":
            ok = actual_header == a.value
        elif a.op == "contains":
            ok = a.value.lower() in actual_header.lower()
        else:
            problem = regex_problem(a.value)
            if problem:
                return _result(i, a, False, problem, a.value, actual_header)
            ok = regex_search(a.value, actual_header)
        verb = {"equals": "equal", "contains": "contain", "matches": "match"}[a.op]
        return _result(
            i,
            a,
            ok,
            f"Header {a.name} {'does' if ok else 'does not'} {verb} '{_short(a.value)}' (actual: '{_short(actual_header)}').",
            a.value,
            actual_header,
        )

    if isinstance(a, JsonPathAssertion):
        if not result.json_valid:
            return _result(i, a, False, "The response body is not valid JSON.", a.value, None)
        try:
            matches = jsonpath.query(result.json_body, a.path)
        except jsonpath.JsonPathError as exc:
            return _result(i, a, False, str(exc), a.value, None)
        if a.op == "exists":
            return _result(
                i,
                a,
                bool(matches),
                f"{a.path} {'exists' if matches else 'was not found'}.",
                "exists",
                _short(matches[0]) if matches else None,
            )
        if a.op == "not_exists":
            return _result(
                i, a, not matches, f"{a.path} {'is absent' if not matches else 'exists'}.", "absent", None
            )
        if not matches:
            return _result(i, a, False, f"{a.path} was not found in the response.", a.value, None)
        actual_value = matches[0] if len(matches) == 1 else matches
        ok = _compare(a.op, actual_value, a.value)
        op_text = a.op.replace("_", " ")
        return _result(
            i, a, ok,
            f"{a.path} {op_text} {_short(a.value)}: {'yes' if ok else 'no'} (actual: {_short(actual_value)}).",
            a.value, actual_value if len(json.dumps(actual_value, default=str)) < 2000 else _short(actual_value),
        )  # fmt: skip

    if isinstance(a, BodyContainsAssertion):
        body = result.body_text or ""
        found = a.value in body
        ok = not found if a.negate else found
        verb = "does not contain" if not found else "contains"
        return _result(
            i, a, ok, f"The body {verb} '{_short(a.value)}'.", ("not " if a.negate else "") + a.value, found
        )

    if isinstance(a, SchemaAssertion):
        if not result.json_valid:
            return _result(
                i, a, False, "The response body is not valid JSON, so it cannot match a JSON schema."
            )
        document, version, cache_key = None, "3.1.0", None
        if a.source == "endpoint":
            if schema_resolver is None:
                return _result(i, a, False, "The endpoint schema is not available.")
            schema, document, version, cache_key = schema_resolver(a)
            if schema is None:
                return _result(
                    i,
                    a,
                    False,
                    f"The specification documents no JSON schema for status {a.status} of this endpoint.",
                )
        else:
            schema = a.schema_
            if not schema:
                return _result(i, a, False, "No schema was given.")
        problems = schema_check.validate(
            result.json_body, schema, document=document, version=version, cache_key=cache_key
        )
        if problems:
            return _result(
                i,
                a,
                False,
                "The body does not match the schema: " + "; ".join(problems[:3]),
                "matches schema",
                problems,
            )
        return _result(i, a, True, "The body matches the schema.", "matches schema", "matches")

    if isinstance(a, ResponseTimeAssertion):
        if status is None:
            return _result(i, a, False, "No response was received.", a.max_ms, result.duration_ms)
        ok = result.duration_ms <= a.max_ms
        return _result(
            i,
            a,
            ok,
            f"Response time {result.duration_ms} ms {'is within' if ok else 'exceeds'} {a.max_ms} ms.",
            a.max_ms,
            result.duration_ms,
        )

    if isinstance(a, ResponseSizeAssertion):
        ok = result.size_bytes <= a.max_bytes and not result.truncated
        return _result(
            i,
            a,
            ok,
            f"Response size {result.size_bytes} bytes {'is within' if ok else 'exceeds'} {a.max_bytes} bytes.",
            a.max_bytes,
            result.size_bytes,
        )

    if isinstance(a, AuthAssertion):
        if a.expect == "accepted":
            if status is None:
                return _result(i, a, False, "No response was received.")
            ok = status not in (401, 403)
            return _result(
                i,
                a,
                ok,
                f"The credentials were {'accepted' if ok else 'rejected'} (status {status}).",
                "not 401/403",
                status,
            )
        if unauthenticated is None:
            return _result(i, a, False, "The unauthenticated request could not be sent.")
        bare = unauthenticated()
        if bare.status_code is None:
            return _result(
                i,
                a,
                False,
                f"The request without credentials failed: {str((bare.error or {}).get('message', 'no response')).rstrip('.')}.",
            )
        ok = bare.status_code in (401, 403)
        return _result(
            i, a, ok,
            f"Without credentials the API answered {bare.status_code}" + (" - authentication is enforced." if ok else " - expected 401 or 403."),
            "401 or 403", bare.status_code,
        )  # fmt: skip
    return _result(i, a, False, "Unknown assertion type.")
