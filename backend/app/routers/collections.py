"""Collections, nested folders and saved requests."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.deps import ProjectContext, get_in_project, not_found, project_context, project_role
from app.engine.spec import RequestSpec, store_request
from app.models import Collection, Endpoint, Folder, Role, SavedRequest
from app.schemas import saved_request_out

router = APIRouter(prefix="/api/workspaces/{workspace_id}/projects/{project_id}", tags=["collections"])

MAX_COLLECTIONS = 100
MAX_REQUESTS_PER_COLLECTION = 1000
MAX_FOLDER_DEPTH = 5


class CollectionIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)


class CollectionPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    position: int | None = Field(default=None, ge=0, le=100_000)


class FolderIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    parent_id: uuid.UUID | None = None


class FolderPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    parent_id: uuid.UUID | None = None
    move_to_root: bool = False
    position: int | None = Field(default=None, ge=0, le=100_000)


class SavedRequestIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    collection_id: uuid.UUID
    folder_id: uuid.UUID | None = None
    endpoint_id: uuid.UUID | None = None
    request: RequestSpec


class SavedRequestPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    collection_id: uuid.UUID | None = None
    folder_id: uuid.UUID | None = None
    move_to_root: bool = False
    position: int | None = Field(default=None, ge=0, le=100_000)
    request: RequestSpec | None = None


def collection_out(c: Collection) -> dict[str, Any]:
    return {
        "id": c.id,
        "name": c.name,
        "description": c.description,
        "position": c.position,
        "updated_at": c.updated_at,
    }


def folder_out(f: Folder) -> dict[str, Any]:
    return {
        "id": f.id,
        "collection_id": f.collection_id,
        "parent_id": f.parent_id,
        "name": f.name,
        "position": f.position,
    }


def _check_request_size(spec: RequestSpec) -> None:
    limit = get_settings().max_request_body_bytes
    if len(spec.body.raw.encode("utf-8")) > limit:
        raise HTTPException(
            status_code=413, detail=f"The request body is larger than the {limit // 1024} KB limit."
        )


def _folder_in(db: Session, pctx: ProjectContext, folder_id: uuid.UUID, collection_id: uuid.UUID) -> Folder:
    folder = get_in_project(db, Folder, folder_id, pctx, "Folder")
    if folder.collection_id != collection_id:
        raise HTTPException(status_code=422, detail="The folder belongs to another collection.")
    return folder


def _depth(db: Session, folder: Folder) -> int:
    depth, current, seen = 1, folder, {folder.id}
    while current.parent_id is not None:
        parent = db.get(Folder, current.parent_id)
        if parent is None or parent.id in seen:
            break
        seen.add(parent.id)
        depth += 1
        current = parent
    return depth


def _check_endpoint(db: Session, pctx: ProjectContext, endpoint_id: uuid.UUID | None) -> None:
    if endpoint_id is not None:
        get_in_project(db, Endpoint, endpoint_id, pctx, "Endpoint")


# --------------------------------------------------------------------------- tree


@router.get("/collections")
def list_collections(
    pctx: ProjectContext = Depends(project_context), db: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    """All collections with their folders and request summaries, for the sidebar."""
    collections = db.scalars(
        select(Collection)
        .where(Collection.project_id == pctx.project_id)
        .order_by(Collection.position, Collection.created_at)
    ).all()
    folders = db.scalars(
        select(Folder)
        .where(Folder.project_id == pctx.project_id)
        .order_by(Folder.position, Folder.created_at)
    ).all()
    requests = db.execute(
        select(
            SavedRequest.id, SavedRequest.collection_id, SavedRequest.folder_id, SavedRequest.name,
            SavedRequest.method, SavedRequest.url, SavedRequest.position, SavedRequest.endpoint_id,
        )
        .where(SavedRequest.project_id == pctx.project_id)
        .order_by(SavedRequest.position, SavedRequest.created_at)
    ).all()  # fmt: skip
    out = []
    for c in collections:
        out.append(
            {
                **collection_out(c),
                "folders": [folder_out(f) for f in folders if f.collection_id == c.id],
                "requests": [
                    {
                        "id": r.id, "folder_id": r.folder_id, "name": r.name, "method": r.method, "url": r.url,
                        "position": r.position, "endpoint_id": r.endpoint_id,
                    }
                    for r in requests
                    if r.collection_id == c.id
                ],
            }
        )  # fmt: skip
    return out


# --------------------------------------------------------------------------- collections


@router.post("/collections", status_code=status.HTTP_201_CREATED)
def create_collection(
    body: CollectionIn,
    pctx: ProjectContext = Depends(project_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    count = db.scalar(select(func.count()).where(Collection.project_id == pctx.project_id)) or 0
    if count >= MAX_COLLECTIONS:
        raise HTTPException(
            status_code=409, detail=f"A project can have at most {MAX_COLLECTIONS} collections."
        )
    c = Collection(
        workspace_id=pctx.workspace_id, project_id=pctx.project_id, name=body.name.strip(),
        description=body.description.strip(), position=count,
    )  # fmt: skip
    db.add(c)
    db.commit()
    return {**collection_out(c), "folders": [], "requests": []}


@router.patch("/collections/{collection_id}")
def update_collection(
    collection_id: uuid.UUID,
    body: CollectionPatch,
    pctx: ProjectContext = Depends(project_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    c = get_in_project(db, Collection, collection_id, pctx, "Collection")
    if body.name is not None:
        c.name = body.name.strip()
    if body.description is not None:
        c.description = body.description.strip()
    if body.position is not None:
        c.position = body.position
    db.commit()
    return collection_out(c)


@router.delete("/collections/{collection_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_collection(
    collection_id: uuid.UUID,
    pctx: ProjectContext = Depends(project_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> None:
    db.delete(get_in_project(db, Collection, collection_id, pctx, "Collection"))
    db.commit()


# --------------------------------------------------------------------------- folders


@router.post("/collections/{collection_id}/folders", status_code=status.HTTP_201_CREATED)
def create_folder(
    collection_id: uuid.UUID,
    body: FolderIn,
    pctx: ProjectContext = Depends(project_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    c = get_in_project(db, Collection, collection_id, pctx, "Collection")
    if body.parent_id is not None:
        parent = _folder_in(db, pctx, body.parent_id, c.id)
        if _depth(db, parent) >= MAX_FOLDER_DEPTH:
            raise HTTPException(
                status_code=422, detail=f"Folders can be nested at most {MAX_FOLDER_DEPTH} levels deep."
            )
    position = db.scalar(select(func.count()).where(Folder.collection_id == c.id)) or 0
    f = Folder(
        workspace_id=pctx.workspace_id, project_id=pctx.project_id, collection_id=c.id,
        parent_id=body.parent_id, name=body.name.strip(), position=position,
    )  # fmt: skip
    db.add(f)
    db.commit()
    return folder_out(f)


@router.patch("/folders/{folder_id}")
def update_folder(
    folder_id: uuid.UUID,
    body: FolderPatch,
    pctx: ProjectContext = Depends(project_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    f = get_in_project(db, Folder, folder_id, pctx, "Folder")
    if body.name is not None:
        f.name = body.name.strip()
    if body.position is not None:
        f.position = body.position
    if body.move_to_root:
        f.parent_id = None
    elif body.parent_id is not None:
        parent = _folder_in(db, pctx, body.parent_id, f.collection_id)
        # Refuse cycles: the new parent may not be this folder or one of its descendants.
        current: Folder | None = parent
        while current is not None:
            if current.id == f.id:
                raise HTTPException(status_code=422, detail="A folder cannot be moved inside itself.")
            current = db.get(Folder, current.parent_id) if current.parent_id else None
        if _depth(db, parent) >= MAX_FOLDER_DEPTH:
            raise HTTPException(
                status_code=422, detail=f"Folders can be nested at most {MAX_FOLDER_DEPTH} levels deep."
            )
        f.parent_id = parent.id
    db.commit()
    return folder_out(f)


@router.delete("/folders/{folder_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_folder(
    folder_id: uuid.UUID,
    pctx: ProjectContext = Depends(project_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> None:
    db.delete(get_in_project(db, Folder, folder_id, pctx, "Folder"))
    db.commit()


# --------------------------------------------------------------------------- saved requests


@router.post("/requests", status_code=status.HTTP_201_CREATED)
def create_request(
    body: SavedRequestIn,
    pctx: ProjectContext = Depends(project_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    c = get_in_project(db, Collection, body.collection_id, pctx, "Collection")
    if body.folder_id is not None:
        _folder_in(db, pctx, body.folder_id, c.id)
    _check_endpoint(db, pctx, body.endpoint_id)
    _check_request_size(body.request)
    count = db.scalar(select(func.count()).where(SavedRequest.collection_id == c.id)) or 0
    if count >= MAX_REQUESTS_PER_COLLECTION:
        raise HTTPException(
            status_code=409, detail=f"A collection can hold at most {MAX_REQUESTS_PER_COLLECTION} requests."
        )
    r = SavedRequest(
        workspace_id=pctx.workspace_id,
        project_id=pctx.project_id,
        collection_id=c.id,
        folder_id=body.folder_id,
        endpoint_id=body.endpoint_id,
        name=body.name.strip(),
        method=body.request.method,
        url=body.request.url[:2000],
        request=store_request(body.request),
        position=count,
        created_by=pctx.user.id,
    )
    db.add(r)
    db.commit()
    return saved_request_out(r)


@router.get("/requests/{request_id}")
def get_request(
    request_id: uuid.UUID, pctx: ProjectContext = Depends(project_context), db: Session = Depends(get_db)
) -> dict[str, Any]:
    return saved_request_out(get_in_project(db, SavedRequest, request_id, pctx, "Request"))


@router.patch("/requests/{request_id}")
def update_request(
    request_id: uuid.UUID,
    body: SavedRequestPatch,
    pctx: ProjectContext = Depends(project_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    r = get_in_project(db, SavedRequest, request_id, pctx, "Request")
    if body.name is not None:
        r.name = body.name.strip()
    if body.collection_id is not None and body.collection_id != r.collection_id:
        get_in_project(db, Collection, body.collection_id, pctx, "Collection")
        r.collection_id = body.collection_id
        r.folder_id = None
    if body.move_to_root:
        r.folder_id = None
    elif body.folder_id is not None:
        _folder_in(db, pctx, body.folder_id, r.collection_id)
        r.folder_id = body.folder_id
    if body.position is not None:
        r.position = body.position
    if body.request is not None:
        _check_request_size(body.request)
        r.request = store_request(body.request, previous=r.request)
        r.method = body.request.method
        r.url = body.request.url[:2000]
    db.commit()
    return saved_request_out(r)


@router.post("/requests/{request_id}/duplicate", status_code=status.HTTP_201_CREATED)
def duplicate_request(
    request_id: uuid.UUID,
    pctx: ProjectContext = Depends(project_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    r = get_in_project(db, SavedRequest, request_id, pctx, "Request")
    count = db.scalar(select(func.count()).where(SavedRequest.collection_id == r.collection_id)) or 0
    if count >= MAX_REQUESTS_PER_COLLECTION:
        raise HTTPException(
            status_code=409, detail=f"A collection can hold at most {MAX_REQUESTS_PER_COLLECTION} requests."
        )
    copy = SavedRequest(
        workspace_id=r.workspace_id, project_id=r.project_id, collection_id=r.collection_id, folder_id=r.folder_id,
        endpoint_id=r.endpoint_id, name=f"{r.name} (copy)"[:200], method=r.method, url=r.url,
        request=dict(r.request), position=count, created_by=pctx.user.id,
    )  # fmt: skip
    db.add(copy)
    db.commit()
    return saved_request_out(copy)


@router.delete("/requests/{request_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_request(
    request_id: uuid.UUID,
    pctx: ProjectContext = Depends(project_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> None:
    r = db.scalar(
        select(SavedRequest).where(SavedRequest.id == request_id, SavedRequest.project_id == pctx.project_id)
    )
    if r is None:
        raise not_found("Request")
    db.delete(r)
    db.commit()
