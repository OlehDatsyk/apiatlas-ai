"""Execute requests and tests for a project, and record redacted history."""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.deps import ProjectContext, not_found
from app.engine import engine
from app.engine.spec import RequestSpec, Variables, decrypted_auth, environment_variables, resolve_masked
from app.mocks.runtime import engine_handler
from app.models import ApiSpec, ApiTest, Endpoint, Environment, RequestHistory, TestResult, TestRun
from app.services.redaction import REDACTED, is_sensitive_header
from app.testing.assertions import SchemaAssertion, evaluate, parse_assertions


def load_environment(
    db: Session, pctx: ProjectContext, environment_id: uuid.UUID | str | None
) -> Environment | None:
    if not environment_id:
        return None
    try:
        env_id = uuid.UUID(str(environment_id))
    except ValueError as exc:
        raise not_found("Environment") from exc
    env = db.scalar(
        select(Environment).where(
            Environment.id == env_id,
            Environment.project_id == pctx.project_id,
            Environment.workspace_id == pctx.workspace_id,
        )
    )
    if env is None:
        raise not_found("Environment")
    return env


def variables_for(env: Environment | None) -> Variables:
    return environment_variables(env.variables if env else [])


def _stored_response(result: engine.ExecutionResult) -> dict[str, Any]:
    limit = get_settings().history_body_bytes
    body = result.body_text or ""
    clipped = len(body.encode("utf-8")) > limit
    if clipped:
        body = body.encode("utf-8")[:limit].decode("utf-8", errors="ignore")
    return {
        "reason": result.reason,
        "http_version": result.http_version,
        "headers": [[k, REDACTED if k.lower() == "set-cookie" else v] for k, v in result.headers],
        "content_type": result.content_type,
        "body": body,
        "body_clipped": clipped,
        "is_binary": result.is_binary,
        "truncated": result.truncated,
        "redirects": result.redirects,
        "warnings": result.warnings,
        "final_url": result.final_url,
        "mocked": result.mocked,
    }


def record_history(
    db: Session,
    pctx: ProjectContext,
    result: engine.ExecutionResult,
    *,
    env: Environment | None,
    saved_request_id: uuid.UUID | None = None,
    source: str = "manual",
) -> RequestHistory:
    request = dict(result.request_sent)
    request["headers"] = [
        [k, REDACTED if is_sensitive_header(k) else v] for k, v in request.get("headers", [])
    ]
    entry = RequestHistory(
        workspace_id=pctx.workspace_id,
        project_id=pctx.project_id,
        user_id=pctx.user.id,
        saved_request_id=saved_request_id,
        environment_id=env.id if env else None,
        source=source,
        method=result.method,
        url=(result.url or "")[:4000],
        request=request,
        status_code=result.status_code,
        duration_ms=result.duration_ms,
        size_bytes=result.size_bytes,
        response=_stored_response(result),
        error=result.error,
    )
    db.add(entry)
    db.flush()
    _prune(db, pctx.project_id)
    return entry


def _prune(db: Session, project_id: uuid.UUID) -> None:
    keep = get_settings().history_max_entries
    count = db.scalar(select(func.count()).where(RequestHistory.project_id == project_id)) or 0
    if count <= keep:
        return
    cutoff = db.scalar(
        select(RequestHistory.created_at)
        .where(RequestHistory.project_id == project_id)
        .order_by(RequestHistory.created_at.desc())
        .offset(keep - 1)
        .limit(1)
    )
    if cutoff is not None:
        db.execute(
            delete(RequestHistory).where(
                RequestHistory.project_id == project_id, RequestHistory.created_at < cutoff
            )
        )


def execute(
    db: Session,
    pctx: ProjectContext,
    spec: RequestSpec,
    env: Environment | None,
    *,
    stored_request: dict[str, Any] | None = None,
) -> engine.ExecutionResult:
    spec = resolve_masked(spec, stored_request)
    return engine.execute(spec, variables_for(env), mock_handler=engine_handler(db))


# --------------------------------------------------------------------------- tests


def _schema_resolver(db: Session, pctx: ProjectContext) -> Any:
    def resolve(a: SchemaAssertion) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str, str]:
        try:
            endpoint_id = uuid.UUID(str(a.endpoint_id))
        except ValueError:
            return None, None, "", ""
        ep = db.scalar(
            select(Endpoint).where(Endpoint.id == endpoint_id, Endpoint.project_id == pctx.project_id)
        )
        if ep is None:
            return None, None, "", ""
        spec = db.get(ApiSpec, ep.spec_id)
        if spec is None:
            return None, None, "", ""
        response = next((r for r in ep.responses if r["status"] == a.status), None)
        if response is None:
            return None, None, "", ""
        media = [m for m in response.get("content", []) if m.get("schema")]
        if a.media_type:
            media = [m for m in media if m["media_type"] == a.media_type]
        chosen = next((m for m in media if "json" in m["media_type"]), media[0] if media else None)
        if chosen is None:
            return None, None, "", ""
        return chosen["schema"], spec.document, spec.spec_version, f"{spec.id}:{spec.sha256}"

    return resolve


def run_test(db: Session, pctx: ProjectContext, test: ApiTest, env: Environment | None) -> dict[str, Any]:
    spec = RequestSpec.model_validate({**test.request, "auth": {}})
    variables = variables_for(env)
    handler = engine_handler(db)
    spec = spec.model_copy(update={"auth": decrypted_auth(test.request.get("auth"))})
    result = engine.execute(spec, variables, mock_handler=handler)
    history = record_history(db, pctx, result, env=env, source="test")
    try:
        assertions = parse_assertions(test.assertions)
    except Exception as exc:
        return {
            "status": "error",
            "result": result,
            "history": history,
            "assertion_results": [],
            "error": f"Invalid assertions: {exc}",
        }

    def unauthenticated() -> engine.ExecutionResult:
        bare = spec.model_copy(update={"auth": spec.auth.model_copy(update={"type": "none"})})
        bare = bare.model_copy(
            update={
                "headers": [
                    h
                    for h in bare.headers
                    if h.key.lower() not in ("authorization", "cookie") and not is_sensitive_header(h.key)
                ]
            }
        )
        return engine.execute(bare, environment_variables(env.variables if env else []), mock_handler=handler)

    outcomes = evaluate(
        assertions, result, schema_resolver=_schema_resolver(db, pctx), unauthenticated=unauthenticated
    )
    if result.error and result.status_code is None:
        status = "error"
    elif not outcomes:
        status = "passed" if result.status_code is not None else "error"
    else:
        status = "passed" if all(o["passed"] for o in outcomes) else "failed"
    error = (result.error or {}).get("message", "") if result.error else ""
    return {
        "status": status,
        "result": result,
        "history": history,
        "assertion_results": outcomes,
        "error": error,
    }


def run_tests(
    db: Session,
    pctx: ProjectContext,
    tests: list[ApiTest],
    env: Environment | None,
    *,
    name: str,
    suite_id: uuid.UUID | None = None,
) -> TestRun:
    s = get_settings()
    started = time.perf_counter()
    deadline = started + s.run_deadline_seconds
    run = TestRun(
        workspace_id=pctx.workspace_id,
        project_id=pctx.project_id,
        suite_id=suite_id,
        environment_id=env.id if env else None,
        name=name[:200],
        status="running",
        total=len(tests),
        triggered_by=pctx.user.id,
    )
    db.add(run)
    db.flush()
    now = datetime.now(UTC)
    for position, test in enumerate(tests):
        if time.perf_counter() > deadline:
            db.add(
                TestResult(
                    workspace_id=pctx.workspace_id, run_id=run.id, test_id=test.id, test_name=test.name,
                    position=position, status="skipped", error=f"Skipped: the run reached its {s.run_deadline_seconds} s limit.",
                )
            )  # fmt: skip
            run.skipped += 1
            continue
        outcome = run_test(db, pctx, test, env)
        result: engine.ExecutionResult = outcome["result"]
        db.add(
            TestResult(
                workspace_id=pctx.workspace_id,
                run_id=run.id,
                test_id=test.id,
                history_id=outcome["history"].id,
                test_name=test.name,
                position=position,
                status=outcome["status"],
                status_code=result.status_code,
                duration_ms=result.duration_ms,
                assertion_results=outcome["assertion_results"],
                error=outcome["error"][:2000],
            )
        )
        test.last_status = outcome["status"]
        test.last_run_at = now
        if outcome["status"] == "passed":
            run.passed += 1
        elif outcome["status"] == "failed":
            run.failed += 1
        else:
            run.errored += 1
    run.duration_ms = int((time.perf_counter() - started) * 1000)
    if run.failed:
        run.status = "failed"
    elif run.errored or run.skipped or run.total == 0:
        run.status = "error"
    else:
        run.status = "passed"
    return run
