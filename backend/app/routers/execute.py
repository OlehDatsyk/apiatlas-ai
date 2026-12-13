"""Send requests through the guarded engine, and browse the redacted request history."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.deps import ProjectContext, get_in_project, project_context, project_role
from app.engine.spec import RequestSpec
from app.models import RequestHistory, Role, SavedRequest
from app.ratelimit import enforce
from app.schemas import history_out
from app.services import execution

router = APIRouter(prefix="/api/workspaces/{workspace_id}/projects/{project_id}", tags=["requests"])


class ExecuteIn(BaseModel):
    request: RequestSpec
    saved_request_id: uuid.UUID | None = None
    environment_id: uuid.UUID | None = None


def enforce_send_limits(request: Request, pctx: ProjectContext, cost: int = 1) -> None:
    """Per-user and per-workspace budgets for outbound requests (tests count each request they send)."""
    s = get_settings()
    for _ in range(max(1, cost)):
        enforce(
            request,
            "send-user",
            limit=s.requests_per_minute_per_user,
            window_seconds=60,
            subject=str(pctx.user.id),
        )
        enforce(
            request, "send-workspace", limit=s.requests_per_minute_per_workspace, window_seconds=60,
            subject=str(pctx.workspace_id),
        )  # fmt: skip


@router.post("/execute")
def execute_request(
    body: ExecuteIn,
    request: Request,
    pctx: ProjectContext = Depends(project_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    enforce_send_limits(request, pctx)
    limit = get_settings().max_request_body_bytes
    if len(body.request.body.raw.encode("utf-8")) > limit:
        raise HTTPException(
            status_code=413, detail=f"The request body is larger than the {limit // 1024} KB limit."
        )
    stored = None
    if body.saved_request_id is not None:
        saved = get_in_project(db, SavedRequest, body.saved_request_id, pctx, "Request")
        stored = saved.request
    env = execution.load_environment(db, pctx, body.environment_id)
    result = execution.execute(db, pctx, body.request, env, stored_request=stored)
    history = execution.record_history(db, pctx, result, env=env, saved_request_id=body.saved_request_id)
    db.commit()
    return {**result.to_dict(), "history_id": history.id}


@router.get("/history")
def list_history(
    pctx: ProjectContext = Depends(project_context),
    db: Session = Depends(get_db),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, le=100_000),
    source: str = Query("", max_length=20),
    saved_request_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    stmt = select(RequestHistory).where(
        RequestHistory.project_id == pctx.project_id, RequestHistory.workspace_id == pctx.workspace_id
    )
    if source:
        stmt = stmt.where(RequestHistory.source == source)
    if saved_request_id:
        stmt = stmt.where(RequestHistory.saved_request_id == saved_request_id)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(RequestHistory.created_at.desc()).limit(limit).offset(offset)).all()
    return {"total": total, "items": [history_out(h) for h in rows]}


@router.get("/history/{history_id}")
def get_history(
    history_id: uuid.UUID, pctx: ProjectContext = Depends(project_context), db: Session = Depends(get_db)
) -> dict[str, Any]:
    return history_out(get_in_project(db, RequestHistory, history_id, pctx, "History entry"), full=True)


@router.delete("/history/{history_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_history(
    history_id: uuid.UUID,
    pctx: ProjectContext = Depends(project_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> None:
    db.delete(get_in_project(db, RequestHistory, history_id, pctx, "History entry"))
    db.commit()


@router.delete("/history", status_code=status.HTTP_204_NO_CONTENT)
def clear_history(
    pctx: ProjectContext = Depends(project_role(Role.MEMBER)), db: Session = Depends(get_db)
) -> None:
    db.execute(delete(RequestHistory).where(RequestHistory.project_id == pctx.project_id))
    db.commit()
