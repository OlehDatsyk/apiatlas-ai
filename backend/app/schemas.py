"""Response shapes shared by several routers."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.engine.spec import MASK, masked_request
from app.models import (
    ApiSpec,
    ApiTest,
    Endpoint,
    Environment,
    MockRoute,
    MockServer,
    Project,
    RequestHistory,
    SavedRequest,
    TestResult,
    TestRun,
    User,
    Workspace,
)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    email: str
    full_name: str
    last_workspace_id: uuid.UUID | None = None
    created_at: datetime


def user_out(user: User) -> UserOut:
    return UserOut.model_validate(user)


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105 - OAuth token type, not a secret
    expires_in: int
    user: UserOut


def workspace_out(w: Workspace, role: str) -> dict[str, Any]:
    return {"id": w.id, "name": w.name, "ai_enabled": w.ai_enabled, "role": role, "created_at": w.created_at}


def project_out(p: Project, counts: dict[str, int] | None = None) -> dict[str, Any]:
    return {
        "id": p.id,
        "name": p.name,
        "description": p.description,
        "visibility": p.visibility,
        "created_by": p.created_by,
        "created_at": p.created_at,
        "updated_at": p.updated_at,
        "counts": counts or {},
    }


def spec_out(s: ApiSpec, *, full: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": s.id,
        "name": s.name,
        "source_format": s.source_format,
        "spec_version": s.spec_version,
        "title": s.title,
        "api_version": s.api_version,
        "endpoint_count": s.endpoint_count,
        "error_count": s.error_count,
        "warning_count": s.warning_count,
        "size_bytes": len(s.original.encode("utf-8")),
        "sha256": s.sha256,
        "created_at": s.created_at,
    }
    if full:
        out.update(
            description=s.description,
            servers=s.servers,
            security_schemes=s.security_schemes,
            global_security=s.global_security,
            tags=s.tags,
            issues=s.issues,
        )
    return out


def endpoint_summary(e: Endpoint) -> dict[str, Any]:
    return {
        "id": e.id,
        "spec_id": e.spec_id,
        "method": e.method,
        "path": e.path,
        "operation_id": e.operation_id,
        "summary": e.summary,
        "tags": e.tags,
        "deprecated": e.deprecated,
    }


def endpoint_out(e: Endpoint) -> dict[str, Any]:
    return {
        **endpoint_summary(e),
        "description": e.description,
        "parameters": e.parameters,
        "request_body": e.request_body,
        "responses": e.responses,
        "security": e.security,
        "servers": e.servers,
        "pointer": e.pointer,
    }


def saved_request_out(r: SavedRequest) -> dict[str, Any]:
    return {
        "id": r.id,
        "collection_id": r.collection_id,
        "folder_id": r.folder_id,
        "endpoint_id": r.endpoint_id,
        "name": r.name,
        "method": r.method,
        "url": r.url,
        "position": r.position,
        "request": masked_request(r.request),
        "updated_at": r.updated_at,
    }


def environment_out(e: Environment) -> dict[str, Any]:
    return {
        "id": e.id,
        "name": e.name,
        "variables": [
            {
                "name": v.get("name", ""),
                "value": (MASK if v.get("value") else "") if v.get("secret") else v.get("value", ""),
                "secret": bool(v.get("secret")),
            }
            for v in e.variables
        ],
        "updated_at": e.updated_at,
    }


def history_out(h: RequestHistory, *, full: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": h.id,
        "method": h.method,
        "url": h.url,
        "status_code": h.status_code,
        "duration_ms": h.duration_ms,
        "size_bytes": h.size_bytes,
        "source": h.source,
        "error": h.error,
        "saved_request_id": h.saved_request_id,
        "environment_id": h.environment_id,
        "user_id": h.user_id,
        "created_at": h.created_at,
    }
    if full:
        out.update(request=h.request, response=h.response)
    return out


def test_out(t: ApiTest) -> dict[str, Any]:
    return {
        "id": t.id,
        "name": t.name,
        "description": t.description,
        "endpoint_id": t.endpoint_id,
        "request": masked_request(t.request),
        "assertions": t.assertions,
        "source": t.source,
        "last_status": t.last_status,
        "last_run_at": t.last_run_at,
        "updated_at": t.updated_at,
    }


def run_out(r: TestRun, results: list[TestResult] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": r.id,
        "name": r.name,
        "suite_id": r.suite_id,
        "environment_id": r.environment_id,
        "status": r.status,
        "total": r.total,
        "passed": r.passed,
        "failed": r.failed,
        "errored": r.errored,
        "skipped": r.skipped,
        "duration_ms": r.duration_ms,
        "created_at": r.created_at,
    }
    if results is not None:
        out["results"] = [
            {
                "id": x.id,
                "test_id": x.test_id,
                "history_id": x.history_id,
                "test_name": x.test_name,
                "status": x.status,
                "status_code": x.status_code,
                "duration_ms": x.duration_ms,
                "assertion_results": x.assertion_results,
                "error": x.error,
            }
            for x in results
        ]
    return out


def mock_out(m: MockServer, base_url: str, routes: list[MockRoute] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": m.id,
        "name": m.name,
        "slug": m.slug,
        "enabled": m.enabled,
        "url": f"{base_url.rstrip('/')}/mock/{m.slug}",
        "created_at": m.created_at,
    }
    if routes is not None:
        out["routes"] = [route_out(r) for r in routes]
    return out


def route_out(r: MockRoute) -> dict[str, Any]:
    return {
        "id": r.id,
        "method": r.method,
        "path": r.path,
        "status_code": r.status_code,
        "headers": r.headers,
        "body": r.body,
        "schema": r.schema,
        "description": r.description,
        "enabled": r.enabled,
        "position": r.position,
    }
