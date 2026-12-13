"""Environments: named variable sets. Secret values are encrypted at rest and never returned."""

from __future__ import annotations

import re
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import ProjectContext, get_in_project, project_context, project_role
from app.engine.spec import MASK
from app.models import Environment, Role
from app.schemas import environment_out
from app.services import audit, crypto

router = APIRouter(
    prefix="/api/workspaces/{workspace_id}/projects/{project_id}/environments", tags=["environments"]
)

MAX_ENVIRONMENTS = 30
VAR_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_.\-]{0,63}$")


class VariableIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    value: str = Field(default="", max_length=8192)
    secret: bool = False


class EnvironmentIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    variables: list[VariableIn] = Field(default_factory=list, max_length=100)


class EnvironmentPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    variables: list[VariableIn] | None = Field(default=None, max_length=100)


def stored_variables(
    new: list[VariableIn], previous: list[dict[str, Any]] | None = None
) -> list[dict[str, Any]]:
    """Validate and encrypt. A secret whose value is ``MASK`` keeps its stored value."""
    old = {v.get("name"): v for v in previous or []}
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for var in new:
        name = var.name.strip()
        if not VAR_NAME.match(name):
            raise HTTPException(
                status_code=422,
                detail=f"'{name[:40]}' is not a valid variable name (letters, digits, _ . -; must not start with a digit).",
            )
        if name in seen:
            raise HTTPException(status_code=422, detail=f"The variable '{name}' is defined twice.")
        seen.add(name)
        if var.value == MASK:
            prior = old.get(name)
            if not var.secret or not prior or not prior.get("secret"):
                raise HTTPException(status_code=422, detail=f"Enter the value of '{name}' again.")
            out.append({"name": name, "value": prior.get("value", ""), "secret": True})
            continue
        value = crypto.encrypt(var.value) if var.secret and var.value else var.value
        out.append({"name": name, "value": value, "secret": var.secret})
    return out


@router.get("")
def list_environments(
    pctx: ProjectContext = Depends(project_context), db: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    envs = db.scalars(
        select(Environment).where(Environment.project_id == pctx.project_id).order_by(Environment.name)
    ).all()
    return [environment_out(e) for e in envs]


@router.post("", status_code=status.HTTP_201_CREATED)
def create_environment(
    body: EnvironmentIn,
    pctx: ProjectContext = Depends(project_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    count = db.scalar(select(func.count()).where(Environment.project_id == pctx.project_id)) or 0
    if count >= MAX_ENVIRONMENTS:
        raise HTTPException(
            status_code=409, detail=f"A project can have at most {MAX_ENVIRONMENTS} environments."
        )
    env = Environment(
        workspace_id=pctx.workspace_id,
        project_id=pctx.project_id,
        name=body.name.strip(),
        variables=stored_variables(body.variables),
    )
    db.add(env)
    db.flush()
    audit.record(
        db, "environment.created", workspace_id=pctx.workspace_id, user_id=pctx.user.id, target_type="environment",
        target_id=env.id, ip_address=pctx.ip,
    )  # fmt: skip
    db.commit()
    return environment_out(env)


@router.get("/{environment_id}")
def get_environment(
    environment_id: uuid.UUID, pctx: ProjectContext = Depends(project_context), db: Session = Depends(get_db)
) -> dict[str, Any]:
    return environment_out(get_in_project(db, Environment, environment_id, pctx, "Environment"))


@router.patch("/{environment_id}")
def update_environment(
    environment_id: uuid.UUID,
    body: EnvironmentPatch,
    pctx: ProjectContext = Depends(project_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    env = get_in_project(db, Environment, environment_id, pctx, "Environment")
    if body.name is not None:
        env.name = body.name.strip()
    if body.variables is not None:
        env.variables = stored_variables(body.variables, env.variables)
    audit.record(
        db, "environment.updated", workspace_id=pctx.workspace_id, user_id=pctx.user.id, target_type="environment",
        target_id=env.id, ip_address=pctx.ip,
    )  # fmt: skip
    db.commit()
    return environment_out(env)


@router.post("/{environment_id}/duplicate", status_code=status.HTTP_201_CREATED)
def duplicate_environment(
    environment_id: uuid.UUID,
    pctx: ProjectContext = Depends(project_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    env = get_in_project(db, Environment, environment_id, pctx, "Environment")
    count = db.scalar(select(func.count()).where(Environment.project_id == pctx.project_id)) or 0
    if count >= MAX_ENVIRONMENTS:
        raise HTTPException(
            status_code=409, detail=f"A project can have at most {MAX_ENVIRONMENTS} environments."
        )
    copy = Environment(
        workspace_id=env.workspace_id, project_id=env.project_id, name=f"{env.name} (copy)"[:120],
        variables=[dict(v) for v in env.variables],
    )  # fmt: skip
    db.add(copy)
    db.commit()
    return environment_out(copy)


@router.delete("/{environment_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_environment(
    environment_id: uuid.UUID,
    pctx: ProjectContext = Depends(project_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> None:
    env = get_in_project(db, Environment, environment_id, pctx, "Environment")
    audit.record(
        db, "environment.deleted", workspace_id=pctx.workspace_id, user_id=pctx.user.id, target_type="environment",
        target_id=env.id, details={"name": env.name}, ip_address=pctx.ip,
    )  # fmt: skip
    db.delete(env)
    db.commit()
