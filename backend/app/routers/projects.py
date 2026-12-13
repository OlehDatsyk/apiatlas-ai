"""Projects inside a workspace, their visibility and the members they are shared with."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.deps import (
    ProjectContext,
    WorkspaceContext,
    can_see_project,
    not_found,
    project_context,
    require_role,
    workspace_context,
)
from app.models import (
    ApiSpec,
    ApiTest,
    Collection,
    Endpoint,
    Environment,
    Membership,
    MockServer,
    Project,
    ProjectShare,
    RequestHistory,
    Role,
    SavedRequest,
    User,
)
from app.schemas import project_out
from app.services import audit

router = APIRouter(prefix="/api/workspaces/{workspace_id}/projects", tags=["projects"])


class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    visibility: Literal["workspace", "restricted"] = "workspace"


class ProjectPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    visibility: Literal["workspace", "restricted"] | None = None


class ShareIn(BaseModel):
    user_id: uuid.UUID


def _counts(db: Session, project_id: uuid.UUID) -> dict[str, int]:
    def count(model: Any) -> int:
        return db.scalar(select(func.count()).select_from(model).where(model.project_id == project_id)) or 0

    return {
        "specs": count(ApiSpec),
        "endpoints": count(Endpoint),
        "collections": count(Collection),
        "requests": count(SavedRequest),
        "environments": count(Environment),
        "tests": count(ApiTest),
        "mocks": count(MockServer),
        "history": count(RequestHistory),
    }


def _can_manage(pctx: ProjectContext) -> bool:
    """Admins manage every project; members manage the projects they created."""
    return pctx.at_least(Role.ADMIN) or (
        pctx.at_least(Role.MEMBER) and pctx.project.created_by == pctx.user.id
    )


@router.get("")
def list_projects(
    ctx: WorkspaceContext = Depends(workspace_context), db: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    projects = db.scalars(
        select(Project).where(Project.workspace_id == ctx.workspace_id).order_by(Project.updated_at.desc())
    ).all()
    return [project_out(p, _counts(db, p.id)) for p in projects if can_see_project(db, ctx, p)]


@router.post("", status_code=status.HTTP_201_CREATED)
def create_project(
    body: ProjectIn, ctx: WorkspaceContext = Depends(require_role(Role.MEMBER)), db: Session = Depends(get_db)
) -> dict[str, Any]:
    total = db.scalar(select(func.count()).where(Project.workspace_id == ctx.workspace_id)) or 0
    if total >= get_settings().max_projects_per_workspace:
        raise HTTPException(status_code=409, detail="This workspace reached its project limit.")
    project = Project(
        workspace_id=ctx.workspace_id,
        name=" ".join(body.name.split()),
        description=body.description.strip(),
        visibility=body.visibility,
        created_by=ctx.user.id,
    )
    db.add(project)
    db.flush()
    audit.record(
        db, "project.created", workspace_id=ctx.workspace_id, user_id=ctx.user.id, target_type="project",
        target_id=project.id, ip_address=ctx.ip,
    )  # fmt: skip
    db.commit()
    return project_out(project, _counts(db, project.id))


@router.get("/{project_id}")
def get_project(
    pctx: ProjectContext = Depends(project_context), db: Session = Depends(get_db)
) -> dict[str, Any]:
    return {**project_out(pctx.project, _counts(db, pctx.project_id)), "can_manage": _can_manage(pctx)}


@router.patch("/{project_id}")
def update_project(
    body: ProjectPatch, pctx: ProjectContext = Depends(project_context), db: Session = Depends(get_db)
) -> dict[str, Any]:
    if not _can_manage(pctx):
        raise HTTPException(
            status_code=403, detail="Only the project's creator or a workspace admin can change it."
        )
    p = pctx.project
    if body.name is not None:
        p.name = " ".join(body.name.split())
    if body.description is not None:
        p.description = body.description.strip()
    if body.visibility is not None:
        p.visibility = body.visibility
    audit.record(
        db, "project.updated", workspace_id=pctx.workspace_id, user_id=pctx.user.id, target_type="project",
        target_id=p.id, details=body.model_dump(exclude_none=True, exclude={"description"}), ip_address=pctx.ip,
    )  # fmt: skip
    db.commit()
    return project_out(p, _counts(db, p.id))


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project(pctx: ProjectContext = Depends(project_context), db: Session = Depends(get_db)) -> None:
    if not _can_manage(pctx):
        raise HTTPException(
            status_code=403, detail="Only the project's creator or a workspace admin can delete it."
        )
    audit.record(
        db, "project.deleted", workspace_id=pctx.workspace_id, user_id=pctx.user.id, target_type="project",
        target_id=pctx.project_id, details={"name": pctx.project.name}, ip_address=pctx.ip,
    )  # fmt: skip
    db.delete(pctx.project)
    db.commit()


# --------------------------------------------------------------------------- sharing


def _shares(db: Session, project_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = db.execute(
        select(ProjectShare, User)
        .join(User, User.id == ProjectShare.user_id)
        .where(ProjectShare.project_id == project_id)
        .order_by(ProjectShare.created_at)
    ).all()
    return [
        {"id": s.id, "user_id": u.id, "email": u.email, "full_name": u.full_name, "created_at": s.created_at}
        for s, u in rows
    ]


@router.get("/{project_id}/shares")
def list_shares(
    pctx: ProjectContext = Depends(project_context), db: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    return _shares(db, pctx.project_id)


@router.post("/{project_id}/shares", status_code=status.HTTP_201_CREATED)
def add_share(
    body: ShareIn, pctx: ProjectContext = Depends(project_context), db: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    if not _can_manage(pctx):
        raise HTTPException(
            status_code=403, detail="Only the project's creator or a workspace admin can share it."
        )
    member = db.scalar(
        select(Membership).where(
            Membership.workspace_id == pctx.workspace_id, Membership.user_id == body.user_id
        )
    )
    if member is None:
        raise HTTPException(
            status_code=404, detail="Projects can be shared only with members of this workspace."
        )
    exists = db.scalar(
        select(ProjectShare.id).where(
            ProjectShare.project_id == pctx.project_id, ProjectShare.user_id == body.user_id
        )
    )
    if not exists:
        db.add(ProjectShare(workspace_id=pctx.workspace_id, project_id=pctx.project_id, user_id=body.user_id))
        audit.record(
            db, "project.shared", workspace_id=pctx.workspace_id, user_id=pctx.user.id, target_type="user",
            target_id=body.user_id, details={"project_id": str(pctx.project_id)}, ip_address=pctx.ip,
        )  # fmt: skip
        db.commit()
    return _shares(db, pctx.project_id)


@router.delete("/{project_id}/shares/{share_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_share(
    share_id: uuid.UUID, pctx: ProjectContext = Depends(project_context), db: Session = Depends(get_db)
) -> None:
    if not _can_manage(pctx):
        raise HTTPException(
            status_code=403, detail="Only the project's creator or a workspace admin can change sharing."
        )
    share = db.scalar(
        select(ProjectShare).where(ProjectShare.id == share_id, ProjectShare.project_id == pctx.project_id)
    )
    if share is None:
        raise not_found("Share")
    audit.record(
        db, "project.unshared", workspace_id=pctx.workspace_id, user_id=pctx.user.id, target_type="user",
        target_id=share.user_id, details={"project_id": str(pctx.project_id)}, ip_address=pctx.ip,
    )  # fmt: skip
    db.delete(share)
    db.commit()
