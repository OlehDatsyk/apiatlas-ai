"""Request dependencies: authentication, workspace membership, project access and RBAC.

Every tenant-scoped route lives under ``/api/workspaces/{workspace_id}/...`` and depends on
``workspace_context``. Membership is verified on every request. Project routes additionally depend on
``project_context``, which checks the project belongs to the workspace and that the user may see it
(restricted projects are visible to admins/owners and to the people they were shared with).
Every lookup of a child object filters by ``project_id``: an id from another project or workspace yields 404,
never the object (IDOR protection).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypeVar

import jwt
from fastapi import Depends, HTTPException, Path, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import ROLE_RANK, Membership, Project, ProjectShare, Role, User, Workspace
from app.ratelimit import client_ip
from app.security import decode_token

_bearer = HTTPBearer(auto_error=False)
T = TypeVar("T")


def _unauthorized(detail: str = "Not authenticated") -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED, detail=detail, headers={"WWW-Authenticate": "Bearer"}
    )


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: Session = Depends(get_db),
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise _unauthorized()
    try:
        payload = decode_token(credentials.credentials, "access")
        user_id = uuid.UUID(str(payload["sub"]))
    except (jwt.PyJWTError, KeyError, ValueError) as exc:
        raise _unauthorized("Invalid or expired token") from exc
    user = db.get(User, user_id)
    if user is None or not user.is_active or payload.get("tv") != user.token_version:
        raise _unauthorized("Invalid or expired token")
    return user


@dataclass
class WorkspaceContext:
    workspace: Workspace
    membership: Membership
    user: User
    ip: str

    @property
    def role(self) -> Role:
        return Role(self.membership.role)

    @property
    def workspace_id(self) -> uuid.UUID:
        return self.workspace.id

    def at_least(self, role: Role) -> bool:
        return ROLE_RANK[self.role] >= ROLE_RANK[role]


def workspace_context(
    request: Request,
    workspace_id: uuid.UUID = Path(...),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> WorkspaceContext:
    row = db.execute(
        select(Membership, Workspace)
        .join(Workspace, Workspace.id == Membership.workspace_id)
        .where(Membership.workspace_id == workspace_id, Membership.user_id == user.id)
    ).first()
    if row is None:
        # Same response whether the workspace exists or not.
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found")
    membership, workspace = row
    return WorkspaceContext(workspace=workspace, membership=membership, user=user, ip=client_ip(request))


ROLE_LABEL = {
    Role.VIEWER: "Viewer",
    Role.MEMBER: "Member",
    Role.ADMIN: "Admin",
    Role.OWNER: "Owner",
}


def forbidden(minimum: Role) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=f"This action requires the {ROLE_LABEL[minimum]} role or higher.",
    )


def require_role(minimum: Role) -> Callable[..., WorkspaceContext]:
    def dependency(ctx: WorkspaceContext = Depends(workspace_context)) -> WorkspaceContext:
        if not ctx.at_least(minimum):
            raise forbidden(minimum)
        return ctx

    return dependency


def not_found(kind: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"{kind} not found")


def can_see_project(db: Session, ctx: WorkspaceContext, project: Project) -> bool:
    if project.visibility != "restricted" or ctx.at_least(Role.ADMIN) or project.created_by == ctx.user.id:
        return True
    return bool(
        db.scalar(
            select(ProjectShare.id).where(
                ProjectShare.project_id == project.id, ProjectShare.user_id == ctx.user.id
            )
        )
    )


@dataclass
class ProjectContext:
    ws: WorkspaceContext
    project: Project

    @property
    def project_id(self) -> uuid.UUID:
        return self.project.id

    @property
    def workspace_id(self) -> uuid.UUID:
        return self.ws.workspace_id

    @property
    def user(self) -> User:
        return self.ws.user

    @property
    def ip(self) -> str:
        return self.ws.ip

    def at_least(self, role: Role) -> bool:
        return self.ws.at_least(role)

    def require(self, role: Role) -> None:
        if not self.ws.at_least(role):
            raise forbidden(role)


def project_context(
    project_id: uuid.UUID = Path(...),
    ctx: WorkspaceContext = Depends(workspace_context),
    db: Session = Depends(get_db),
) -> ProjectContext:
    project = db.scalar(
        select(Project).where(Project.id == project_id, Project.workspace_id == ctx.workspace_id)
    )
    if project is None or not can_see_project(db, ctx, project):
        raise not_found("Project")
    return ProjectContext(ws=ctx, project=project)


def project_role(minimum: Role) -> Callable[..., ProjectContext]:
    def dependency(pctx: ProjectContext = Depends(project_context)) -> ProjectContext:
        pctx.require(minimum)
        return pctx

    return dependency


def get_in_project[T](
    db: Session, model: type[T], object_id: uuid.UUID, pctx: ProjectContext, kind: str
) -> T:
    """Load a project-owned row or raise 404. Never returns another project's or workspace's object."""
    obj: Any = db.scalar(
        select(model).where(
            model.id == object_id,  # type: ignore[attr-defined]
            model.project_id == pctx.project_id,  # type: ignore[attr-defined]
            model.workspace_id == pctx.workspace_id,  # type: ignore[attr-defined]
        )
    )
    if obj is None:
        raise not_found(kind)
    return obj
