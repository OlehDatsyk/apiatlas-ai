"""API tests (request + assertions), suites, runs and results."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.deps import ProjectContext, get_in_project, project_context, project_role
from app.engine.spec import RequestSpec, store_request
from app.models import ApiTest, Endpoint, Role, TestResult, TestRun, TestSuite
from app.routers.execute import enforce_send_limits
from app.schemas import run_out, test_out
from app.services import audit, execution
from app.testing.assertions import dump_assertions, parse_assertions

router = APIRouter(prefix="/api/workspaces/{workspace_id}/projects/{project_id}", tags=["tests"])

MAX_TESTS = 500
MAX_SUITES = 50
MAX_ASSERTIONS = 50


class TestIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=4000)
    endpoint_id: uuid.UUID | None = None
    request: RequestSpec
    assertions: list[dict[str, Any]] = Field(default_factory=list, max_length=MAX_ASSERTIONS)
    source: Literal["manual", "ai", "rules", "specification"] = "manual"


class TestPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    endpoint_id: uuid.UUID | None = None
    request: RequestSpec | None = None
    assertions: list[dict[str, Any]] | None = Field(default=None, max_length=MAX_ASSERTIONS)


class BulkTestsIn(BaseModel):
    tests: list[TestIn] = Field(min_length=1, max_length=50)


class RunIn(BaseModel):
    test_ids: list[uuid.UUID] = Field(min_length=1, max_length=1000)
    environment_id: uuid.UUID | None = None
    name: str = Field(default="Ad-hoc run", max_length=200)


class RunOptions(BaseModel):
    environment_id: uuid.UUID | None = None


class SuiteIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    test_ids: list[uuid.UUID] = Field(default_factory=list, max_length=1000)


class SuitePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    test_ids: list[uuid.UUID] | None = Field(default=None, max_length=1000)


def _assertions(raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
    try:
        return dump_assertions(parse_assertions(raw))
    except ValidationError as exc:
        problems = [
            f"assertion {err['loc'][0] + 1 if err['loc'] and isinstance(err['loc'][0], int) else '?'}: {err['msg']}"
            for err in exc.errors()[:5]
        ]
        raise HTTPException(status_code=422, detail="Invalid assertions: " + "; ".join(problems)) from exc
    except ValueError as exc:  # JSONPath syntax or unsafe regular expressions
        raise HTTPException(status_code=422, detail=f"Invalid assertions: {exc}") from exc


def _check_endpoint(db: Session, pctx: ProjectContext, endpoint_id: uuid.UUID | None) -> None:
    if endpoint_id is not None:
        get_in_project(db, Endpoint, endpoint_id, pctx, "Endpoint")


def _check_body(spec: RequestSpec) -> None:
    limit = get_settings().max_request_body_bytes
    if len(spec.body.raw.encode("utf-8")) > limit:
        raise HTTPException(
            status_code=413, detail=f"The request body is larger than the {limit // 1024} KB limit."
        )


def _new_test(db: Session, pctx: ProjectContext, body: TestIn) -> ApiTest:
    _check_endpoint(db, pctx, body.endpoint_id)
    _check_body(body.request)
    test = ApiTest(
        workspace_id=pctx.workspace_id,
        project_id=pctx.project_id,
        endpoint_id=body.endpoint_id,
        name=body.name.strip(),
        description=body.description.strip(),
        request=store_request(body.request),
        assertions=_assertions(body.assertions),
        source=body.source,
        created_by=pctx.user.id,
    )
    db.add(test)
    return test


def _test_count(db: Session, pctx: ProjectContext) -> int:
    return db.scalar(select(func.count()).where(ApiTest.project_id == pctx.project_id)) or 0


# --------------------------------------------------------------------------- tests


@router.get("/tests")
def list_tests(
    pctx: ProjectContext = Depends(project_context),
    db: Session = Depends(get_db),
    endpoint_id: uuid.UUID | None = None,
) -> list[dict[str, Any]]:
    stmt = select(ApiTest).where(ApiTest.project_id == pctx.project_id)
    if endpoint_id:
        stmt = stmt.where(ApiTest.endpoint_id == endpoint_id)
    return [test_out(t) for t in db.scalars(stmt.order_by(ApiTest.created_at)).all()]


@router.post("/tests", status_code=status.HTTP_201_CREATED)
def create_test(
    body: TestIn, pctx: ProjectContext = Depends(project_role(Role.MEMBER)), db: Session = Depends(get_db)
) -> dict[str, Any]:
    if _test_count(db, pctx) >= MAX_TESTS:
        raise HTTPException(status_code=409, detail=f"A project can have at most {MAX_TESTS} tests.")
    test = _new_test(db, pctx, body)
    db.commit()
    return test_out(test)


@router.post("/tests/bulk", status_code=status.HTTP_201_CREATED)
def create_tests(
    body: BulkTestsIn,
    pctx: ProjectContext = Depends(project_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    """Save several tests at once (for example accepted assistant suggestions). All or nothing."""
    if _test_count(db, pctx) + len(body.tests) > MAX_TESTS:
        raise HTTPException(status_code=409, detail=f"A project can have at most {MAX_TESTS} tests.")
    created = [_new_test(db, pctx, t) for t in body.tests]
    db.commit()
    return [test_out(t) for t in created]


@router.get("/tests/{test_id}")
def get_test(
    test_id: uuid.UUID, pctx: ProjectContext = Depends(project_context), db: Session = Depends(get_db)
) -> dict[str, Any]:
    return test_out(get_in_project(db, ApiTest, test_id, pctx, "Test"))


@router.patch("/tests/{test_id}")
def update_test(
    test_id: uuid.UUID,
    body: TestPatch,
    pctx: ProjectContext = Depends(project_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    test = get_in_project(db, ApiTest, test_id, pctx, "Test")
    if body.name is not None:
        test.name = body.name.strip()
    if body.description is not None:
        test.description = body.description.strip()
    if "endpoint_id" in body.model_fields_set:
        _check_endpoint(db, pctx, body.endpoint_id)
        test.endpoint_id = body.endpoint_id
    if body.request is not None:
        _check_body(body.request)
        test.request = store_request(body.request, previous=test.request)
    if body.assertions is not None:
        test.assertions = _assertions(body.assertions)
    db.commit()
    return test_out(test)


@router.delete("/tests/{test_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_test(
    test_id: uuid.UUID,
    pctx: ProjectContext = Depends(project_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> None:
    db.delete(get_in_project(db, ApiTest, test_id, pctx, "Test"))
    db.commit()


# --------------------------------------------------------------------------- running


def _load_tests(db: Session, pctx: ProjectContext, ids: list[uuid.UUID] | list[str]) -> list[ApiTest]:
    wanted: list[uuid.UUID] = []
    for raw in ids:
        try:
            value = uuid.UUID(str(raw))
        except ValueError:
            continue
        if value not in wanted:
            wanted.append(value)
    if not wanted:
        return []
    found = {
        t.id: t
        for t in db.scalars(
            select(ApiTest).where(
                ApiTest.id.in_(wanted),
                ApiTest.project_id == pctx.project_id,
                ApiTest.workspace_id == pctx.workspace_id,
            )
        ).all()
    }
    return [found[i] for i in wanted if i in found]


def _run(
    request: Request,
    db: Session,
    pctx: ProjectContext,
    tests: list[ApiTest],
    environment_id: uuid.UUID | None,
    name: str,
    suite_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    if not tests:
        raise HTTPException(status_code=422, detail="There are no tests to run.")
    limit = get_settings().max_tests_per_run
    if len(tests) > limit:
        raise HTTPException(status_code=422, detail=f"A run can include at most {limit} tests.")
    enforce_send_limits(request, pctx, cost=len(tests))
    env = execution.load_environment(db, pctx, environment_id)
    run = execution.run_tests(db, pctx, tests, env, name=name, suite_id=suite_id)
    audit.record(
        db, "tests.run", workspace_id=pctx.workspace_id, user_id=pctx.user.id, target_type="run", target_id=run.id,
        details={"total": run.total, "status": run.status}, ip_address=pctx.ip,
    )  # fmt: skip
    db.commit()
    return run_out(run, _results(db, run.id))


def _results(db: Session, run_id: uuid.UUID) -> list[TestResult]:
    return list(
        db.scalars(select(TestResult).where(TestResult.run_id == run_id).order_by(TestResult.position)).all()
    )


@router.post("/tests/{test_id}/run")
def run_one(
    test_id: uuid.UUID,
    body: RunOptions,
    request: Request,
    pctx: ProjectContext = Depends(project_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    test = get_in_project(db, ApiTest, test_id, pctx, "Test")
    return _run(request, db, pctx, [test], body.environment_id, f"Test: {test.name}")


@router.post("/runs")
def run_selected(
    body: RunIn,
    request: Request,
    pctx: ProjectContext = Depends(project_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return _run(
        request,
        db,
        pctx,
        _load_tests(db, pctx, body.test_ids),
        body.environment_id,
        body.name.strip() or "Ad-hoc run",
    )


@router.get("/runs")
def list_runs(
    pctx: ProjectContext = Depends(project_context),
    db: Session = Depends(get_db),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, le=100_000),
    suite_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    stmt = select(TestRun).where(
        TestRun.project_id == pctx.project_id, TestRun.workspace_id == pctx.workspace_id
    )
    if suite_id:
        stmt = stmt.where(TestRun.suite_id == suite_id)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(TestRun.created_at.desc()).limit(limit).offset(offset)).all()
    return {"total": total, "items": [run_out(r) for r in rows]}


@router.get("/runs/{run_id}")
def get_run(
    run_id: uuid.UUID, pctx: ProjectContext = Depends(project_context), db: Session = Depends(get_db)
) -> dict[str, Any]:
    run = get_in_project(db, TestRun, run_id, pctx, "Run")
    return run_out(run, _results(db, run.id))


@router.delete("/runs/{run_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_run(
    run_id: uuid.UUID,
    pctx: ProjectContext = Depends(project_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> None:
    db.delete(get_in_project(db, TestRun, run_id, pctx, "Run"))
    db.commit()


# --------------------------------------------------------------------------- suites


def suite_out(s: TestSuite) -> dict[str, Any]:
    return {
        "id": s.id,
        "name": s.name,
        "description": s.description,
        "test_ids": s.test_ids,
        "updated_at": s.updated_at,
    }


def _suite_ids(db: Session, pctx: ProjectContext, ids: list[uuid.UUID]) -> list[str]:
    tests = _load_tests(db, pctx, ids)
    if len(tests) != len(dict.fromkeys(ids)):
        raise HTTPException(status_code=422, detail="Some tests do not exist in this project.")
    return [str(t.id) for t in tests]


@router.get("/suites")
def list_suites(
    pctx: ProjectContext = Depends(project_context), db: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    suites = db.scalars(
        select(TestSuite).where(TestSuite.project_id == pctx.project_id).order_by(TestSuite.name)
    ).all()
    return [suite_out(s) for s in suites]


@router.post("/suites", status_code=status.HTTP_201_CREATED)
def create_suite(
    body: SuiteIn, pctx: ProjectContext = Depends(project_role(Role.MEMBER)), db: Session = Depends(get_db)
) -> dict[str, Any]:
    count = db.scalar(select(func.count()).where(TestSuite.project_id == pctx.project_id)) or 0
    if count >= MAX_SUITES:
        raise HTTPException(status_code=409, detail=f"A project can have at most {MAX_SUITES} suites.")
    suite = TestSuite(
        workspace_id=pctx.workspace_id, project_id=pctx.project_id, name=body.name.strip(),
        description=body.description.strip(), test_ids=_suite_ids(db, pctx, body.test_ids),
    )  # fmt: skip
    db.add(suite)
    db.commit()
    return suite_out(suite)


@router.patch("/suites/{suite_id}")
def update_suite(
    suite_id: uuid.UUID,
    body: SuitePatch,
    pctx: ProjectContext = Depends(project_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    suite = get_in_project(db, TestSuite, suite_id, pctx, "Suite")
    if body.name is not None:
        suite.name = body.name.strip()
    if body.description is not None:
        suite.description = body.description.strip()
    if body.test_ids is not None:
        suite.test_ids = _suite_ids(db, pctx, body.test_ids)
    db.commit()
    return suite_out(suite)


@router.delete("/suites/{suite_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_suite(
    suite_id: uuid.UUID,
    pctx: ProjectContext = Depends(project_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> None:
    db.delete(get_in_project(db, TestSuite, suite_id, pctx, "Suite"))
    db.commit()


@router.post("/suites/{suite_id}/run")
def run_suite(
    suite_id: uuid.UUID,
    body: RunOptions,
    request: Request,
    pctx: ProjectContext = Depends(project_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    suite = get_in_project(db, TestSuite, suite_id, pctx, "Suite")
    tests = _load_tests(db, pctx, suite.test_ids)
    return _run(request, db, pctx, tests, body.environment_id, f"Suite: {suite.name}", suite_id=suite.id)
