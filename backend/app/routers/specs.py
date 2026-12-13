"""OpenAPI / Swagger import, validation report, endpoint explorer and documentation."""

from __future__ import annotations

import hashlib
import re
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.ai.context import endpoint_view
from app.config import get_settings
from app.db import get_db
from app.deps import ProjectContext, get_in_project, not_found, project_context, project_role
from app.engine.spec import RequestSpec, store_request
from app.models import ApiSpec, Collection, Endpoint, Folder, Role, SavedRequest
from app.openapi.drafts import markdown_docs, request_draft
from app.openapi.loader import SpecLoadError
from app.openapi.parser import Issue, ParsedSpec, parse_spec
from app.ratelimit import enforce
from app.schemas import endpoint_out, endpoint_summary, saved_request_out, spec_out
from app.services import audit

router = APIRouter(prefix="/api/workspaces/{workspace_id}/projects/{project_id}", tags=["openapi"])

MAX_PATH = 1000
_SAFE_FILENAME = re.compile(r"[^A-Za-z0-9._-]+")


class SpecIn(BaseModel):
    name: str = Field(default="", max_length=200)
    content: str = Field(min_length=1)


class SpecTextIn(BaseModel):
    content: str = Field(min_length=1)


def _check_size(content: str) -> None:
    limit = get_settings().max_spec_bytes
    if len(content.encode("utf-8")) > limit:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"The specification is larger than the {limit // (1024 * 1024)} MB limit.",
        )


def _parse(content: str) -> ParsedSpec:
    _check_size(content)
    try:
        parsed = parse_spec(content)
    except SpecLoadError as exc:
        raise HTTPException(
            status_code=422,
            detail={
                "message": str(exc),
                "issues": [{"level": "error", "code": "unreadable", "message": str(exc), "pointer": ""}],
            },
        ) from exc
    if not parsed.spec_version:
        raise HTTPException(
            status_code=422,
            detail={
                "message": "This is not an OpenAPI 3.x or Swagger 2.0 document.",
                "issues": [i.to_dict() for i in parsed.issues],
            },
        )
    # Endpoints the database cannot hold are reported, never dropped silently.
    kept: list[dict[str, Any]] = []
    for ep in parsed.endpoints:
        if len(ep["path"]) > MAX_PATH:
            parsed.issues.append(
                Issue(
                    "error",
                    "path_too_long",
                    f"Path longer than {MAX_PATH} characters was not imported.",
                    ep["pointer"][:300],
                )
            )
            continue
        kept.append(ep)
    parsed.endpoints = kept
    limit = get_settings().max_endpoints_per_spec
    if len(parsed.endpoints) > limit:
        raise HTTPException(
            status_code=422,
            detail={
                "message": f"The specification has {len(parsed.endpoints)} operations; the limit is {limit}.",
                "issues": [],
            },
        )
    return parsed


def _validation_report(parsed: ParsedSpec) -> dict[str, Any]:
    return {
        "spec_version": parsed.spec_version,
        "source_format": parsed.source_format,
        "title": parsed.title,
        "api_version": parsed.api_version,
        "endpoint_count": len(parsed.endpoints),
        "error_count": len(parsed.errors),
        "warning_count": len(parsed.warnings),
        "issues": [i.to_dict() for i in parsed.issues],
        "valid": not parsed.errors,
    }


def _fill(spec: ApiSpec, parsed: ParsedSpec, content: str) -> None:
    spec.source_format = parsed.source_format
    spec.spec_version = parsed.spec_version
    spec.title = parsed.title
    spec.api_version = parsed.api_version
    spec.description = parsed.description
    spec.original = content
    spec.document = parsed.document
    spec.sha256 = hashlib.sha256(content.encode("utf-8")).hexdigest()
    spec.servers = parsed.servers
    spec.security_schemes = parsed.security_schemes
    spec.global_security = parsed.global_security
    spec.tags = parsed.tags
    spec.issues = [i.to_dict() for i in parsed.issues]
    spec.error_count = len(parsed.errors)
    spec.warning_count = len(parsed.warnings)
    spec.endpoint_count = len(parsed.endpoints)


def _add_endpoints(db: Session, pctx: ProjectContext, spec: ApiSpec, parsed: ParsedSpec) -> None:
    for ep in parsed.endpoints:
        db.add(
            Endpoint(
                workspace_id=pctx.workspace_id,
                project_id=pctx.project_id,
                spec_id=spec.id,
                method=ep["method"],
                path=ep["path"],
                operation_id=ep["operation_id"][:300],
                summary=ep["summary"],
                description=ep["description"],
                tags=ep["tags"],
                deprecated=ep["deprecated"],
                parameters=ep["parameters"],
                request_body=ep["request_body"],
                responses=ep["responses"],
                security=ep["security"],
                servers=ep["servers"],
                pointer=ep["pointer"][:1100],
                search_text=ep["search_text"],
                position=ep["position"],
            )
        )


# --------------------------------------------------------------------------- specs


@router.get("/specs")
def list_specs(
    pctx: ProjectContext = Depends(project_context), db: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    specs = db.scalars(
        select(ApiSpec).where(ApiSpec.project_id == pctx.project_id).order_by(ApiSpec.created_at.desc())
    ).all()
    return [spec_out(s) for s in specs]


@router.post("/specs/validate")
def validate_spec(
    body: SpecTextIn, request: Request, pctx: ProjectContext = Depends(project_context)
) -> dict[str, Any]:
    """Validate without saving anything."""
    enforce(request, "spec-validate", limit=30, window_seconds=60, subject=str(pctx.user.id))
    return _validation_report(_parse(body.content))


@router.post("/specs", status_code=status.HTTP_201_CREATED)
def import_spec(
    body: SpecIn,
    request: Request,
    pctx: ProjectContext = Depends(project_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    enforce(request, "spec-import", limit=20, window_seconds=60, subject=str(pctx.user.id))
    count = db.scalar(select(func.count()).where(ApiSpec.project_id == pctx.project_id)) or 0
    if count >= get_settings().max_specs_per_project:
        raise HTTPException(
            status_code=409, detail="This project reached its specification limit. Delete one first."
        )
    parsed = _parse(body.content)
    spec = ApiSpec(
        workspace_id=pctx.workspace_id,
        project_id=pctx.project_id,
        name=(body.name.strip() or parsed.title or "Imported API")[:200],
        created_by=pctx.user.id,
    )
    _fill(spec, parsed, body.content)
    db.add(spec)
    db.flush()
    _add_endpoints(db, pctx, spec, parsed)
    audit.record(
        db, "spec.imported", workspace_id=pctx.workspace_id, user_id=pctx.user.id, target_type="spec", target_id=spec.id,
        details={"version": spec.spec_version, "endpoints": spec.endpoint_count, "errors": spec.error_count}, ip_address=pctx.ip,
    )  # fmt: skip
    db.commit()
    return spec_out(spec, full=True)


@router.put("/specs/{spec_id}")
def reimport_spec(
    spec_id: uuid.UUID,
    body: SpecIn,
    request: Request,
    pctx: ProjectContext = Depends(project_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Replace a specification with a new version. Saved requests and tests keep working but lose their endpoint link."""
    enforce(request, "spec-import", limit=20, window_seconds=60, subject=str(pctx.user.id))
    spec = get_in_project(db, ApiSpec, spec_id, pctx, "Specification")
    parsed = _parse(body.content)
    _fill(spec, parsed, body.content)
    if body.name.strip():
        spec.name = body.name.strip()[:200]
    db.execute(delete(Endpoint).where(Endpoint.spec_id == spec.id))
    _add_endpoints(db, pctx, spec, parsed)
    audit.record(
        db, "spec.reimported", workspace_id=pctx.workspace_id, user_id=pctx.user.id, target_type="spec", target_id=spec.id,
        details={"version": spec.spec_version, "endpoints": spec.endpoint_count}, ip_address=pctx.ip,
    )  # fmt: skip
    db.commit()
    return spec_out(spec, full=True)


@router.get("/specs/{spec_id}")
def get_spec(
    spec_id: uuid.UUID, pctx: ProjectContext = Depends(project_context), db: Session = Depends(get_db)
) -> dict[str, Any]:
    return spec_out(get_in_project(db, ApiSpec, spec_id, pctx, "Specification"), full=True)


def _filename(spec: ApiSpec, ext: str) -> str:
    base = _SAFE_FILENAME.sub("-", spec.name).strip("-")[:80] or "api"
    return f"{base}.{ext}"


@router.get("/specs/{spec_id}/original")
def download_original(
    spec_id: uuid.UUID, pctx: ProjectContext = Depends(project_context), db: Session = Depends(get_db)
) -> Response:
    """The specification exactly as imported, served as an attachment (never rendered as HTML)."""
    spec = get_in_project(db, ApiSpec, spec_id, pctx, "Specification")
    ext = "json" if spec.source_format == "json" else "yaml"
    return PlainTextResponse(
        spec.original,
        headers={
            "Content-Disposition": f'attachment; filename="{_filename(spec, ext)}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/specs/{spec_id}/docs")
def spec_docs(
    spec_id: uuid.UUID, pctx: ProjectContext = Depends(project_context), db: Session = Depends(get_db)
) -> dict[str, Any]:
    spec = get_in_project(db, ApiSpec, spec_id, pctx, "Specification")
    endpoints = db.scalars(
        select(Endpoint).where(Endpoint.spec_id == spec.id).order_by(Endpoint.position)
    ).all()
    return {"filename": _filename(spec, "md"), "markdown": markdown_docs(spec, list(endpoints))}


@router.delete("/specs/{spec_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_spec(
    spec_id: uuid.UUID,
    pctx: ProjectContext = Depends(project_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> None:
    spec = get_in_project(db, ApiSpec, spec_id, pctx, "Specification")
    audit.record(
        db, "spec.deleted", workspace_id=pctx.workspace_id, user_id=pctx.user.id, target_type="spec", target_id=spec.id,
        details={"name": spec.name}, ip_address=pctx.ip,
    )  # fmt: skip
    db.delete(spec)
    db.commit()


@router.post("/specs/{spec_id}/collection", status_code=status.HTTP_201_CREATED)
def collection_from_spec(
    spec_id: uuid.UUID,
    pctx: ProjectContext = Depends(project_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Create a collection with one draft request per endpoint, in folders by tag. Values come from the spec."""
    spec = get_in_project(db, ApiSpec, spec_id, pctx, "Specification")
    endpoints = db.scalars(
        select(Endpoint).where(Endpoint.spec_id == spec.id).order_by(Endpoint.position)
    ).all()
    if not endpoints:
        raise HTTPException(status_code=422, detail="This specification has no endpoints to add.")
    if len(endpoints) > 500:
        raise HTTPException(
            status_code=422,
            detail="Collections can be generated for specifications with up to 500 endpoints.",
        )
    position = db.scalar(select(func.count()).where(Collection.project_id == pctx.project_id)) or 0
    collection = Collection(
        workspace_id=pctx.workspace_id,
        project_id=pctx.project_id,
        name=(spec.title or spec.name)[:120],
        description=f"Generated from the imported specification '{spec.name}'.",
        position=position,
    )
    db.add(collection)
    db.flush()
    folders: dict[str, Folder] = {}
    created: list[SavedRequest] = []
    for i, ep in enumerate(endpoints):
        tag = ep.tags[0] if ep.tags else ""
        folder = None
        if tag:
            folder = folders.get(tag)
            if folder is None:
                folder = Folder(
                    workspace_id=pctx.workspace_id, project_id=pctx.project_id, collection_id=collection.id,
                    name=tag[:120], position=len(folders),
                )  # fmt: skip
                db.add(folder)
                db.flush()
                folders[tag] = folder
        draft = request_draft(ep, spec)
        req = RequestSpec.model_validate(draft["request"])
        saved = SavedRequest(
            workspace_id=pctx.workspace_id,
            project_id=pctx.project_id,
            collection_id=collection.id,
            folder_id=folder.id if folder else None,
            endpoint_id=ep.id,
            name=draft["name"][:200],
            method=req.method,
            url=req.url[:2000],
            request=store_request(req),
            position=i,
            created_by=pctx.user.id,
        )
        db.add(saved)
        created.append(saved)
    audit.record(
        db, "collection.generated", workspace_id=pctx.workspace_id, user_id=pctx.user.id, target_type="collection",
        target_id=collection.id, details={"spec_id": str(spec.id), "requests": len(created)}, ip_address=pctx.ip,
    )  # fmt: skip
    db.commit()
    return {"id": collection.id, "name": collection.name, "requests": [saved_request_out(r) for r in created]}


# --------------------------------------------------------------------------- endpoints


def _like(term: str) -> str:
    return "%" + term.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


@router.get("/endpoints")
def search_endpoints(
    pctx: ProjectContext = Depends(project_context),
    db: Session = Depends(get_db),
    q: str = Query("", max_length=200),
    tag: str = Query("", max_length=200),
    method: str = Query("", max_length=10),
    spec_id: uuid.UUID | None = None,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0, le=100_000),
) -> dict[str, Any]:
    stmt = select(Endpoint).where(
        Endpoint.project_id == pctx.project_id, Endpoint.workspace_id == pctx.workspace_id
    )
    if spec_id:
        stmt = stmt.where(Endpoint.spec_id == spec_id)
    if method:
        stmt = stmt.where(Endpoint.method == method.upper())
    for word in q.split()[:8]:
        stmt = stmt.where(Endpoint.search_text.like(_like(word), escape="\\"))
    if tag:
        stmt = stmt.where(Endpoint.tags.contains([tag]))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(Endpoint.spec_id, Endpoint.position).limit(limit).offset(offset)).all()
    return {"total": total, "items": [endpoint_summary(e) for e in rows]}


def _endpoint_and_spec(db: Session, pctx: ProjectContext, endpoint_id: uuid.UUID) -> tuple[Endpoint, ApiSpec]:
    ep = get_in_project(db, Endpoint, endpoint_id, pctx, "Endpoint")
    spec = db.get(ApiSpec, ep.spec_id)
    if spec is None:
        raise not_found("Specification")
    return ep, spec


@router.get("/endpoints/{endpoint_id}")
def get_endpoint(
    endpoint_id: uuid.UUID, pctx: ProjectContext = Depends(project_context), db: Session = Depends(get_db)
) -> dict[str, Any]:
    ep, spec = _endpoint_and_spec(db, pctx, endpoint_id)
    issues = [i for i in spec.issues if i.get("pointer", "").startswith(ep.pointer)]
    return {
        **endpoint_out(ep),
        "resolved": endpoint_view(ep, spec, schema_budget=3000),
        "issues": issues,
        "spec": spec_out(spec),
        "security_schemes": spec.security_schemes,
        "effective_security": ep.security if ep.security is not None else spec.global_security,
    }


@router.get("/endpoints/{endpoint_id}/draft")
def endpoint_draft(
    endpoint_id: uuid.UUID, pctx: ProjectContext = Depends(project_context), db: Session = Depends(get_db)
) -> dict[str, Any]:
    ep, spec = _endpoint_and_spec(db, pctx, endpoint_id)
    return request_draft(ep, spec)
