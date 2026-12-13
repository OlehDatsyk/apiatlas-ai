"""AI assistant. Facts come from the imported specification; AI output is labelled and validated against it."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.ai import tasks
from app.config import get_settings
from app.db import get_db
from app.deps import ProjectContext, project_role
from app.models import Role
from app.ratelimit import enforce
from app.services import audit, usage

router = APIRouter(prefix="/api/workspaces/{workspace_id}/projects/{project_id}/ai", tags=["ai"])


@router.get("/tasks")
def list_tasks() -> list[str]:
    return list(tasks.TASKS)


@router.post("/{task}")
def run_task(
    task: str,
    request: Request,
    body: dict[str, Any] = Body(default_factory=dict),
    pctx: ProjectContext = Depends(project_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if task not in tasks.TASKS:
        raise HTTPException(status_code=404, detail="Unknown assistant task.")
    if len(str(body)) > 100_000:
        raise HTTPException(status_code=413, detail="The assistant request is too large.")
    enforce(request, "ai-user", limit=20, window_seconds=60, subject=str(pctx.user.id))
    s = get_settings()

    def consume() -> None:
        usage.consume(db, pctx.workspace_id, "ai", s.ai_requests_per_day_per_workspace, "AI requests")

    try:
        result = tasks.run(
            task,
            db,
            project_id=pctx.project_id,
            workspace_id=pctx.workspace_id,
            body=body,
            ai_allowed=pctx.ws.workspace.ai_enabled,
            consume_quota=consume,
        )
    except tasks.TaskError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    audit.record(
        db, "ai.task", workspace_id=pctx.workspace_id, user_id=pctx.user.id, target_type="project", target_id=pctx.project_id,
        details={"task": task, "source": result.get("source"), "provider": result.get("provider")}, ip_address=pctx.ip,
    )  # fmt: skip
    db.commit()
    return result
