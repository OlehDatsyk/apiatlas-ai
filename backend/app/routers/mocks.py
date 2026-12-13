"""Mock API builder: static routes with fixed status, headers and JSON/text bodies. No code is ever executed."""

from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.deps import ProjectContext, get_in_project, not_found, project_context, project_role
from app.engine.spec import HTTP_METHODS
from app.mocks.runtime import find_reply, mock_url, new_slug, validate_headers, validate_path
from app.models import ApiSpec, Endpoint, Environment, MockRoute, MockServer, Role
from app.openapi.refs import example_from_schema
from app.ratelimit import client_ip, enforce
from app.routers.environments import MAX_ENVIRONMENTS
from app.schemas import environment_out, mock_out, route_out
from app.services import audit
from app.testing.schema_check import validate as validate_schema

router = APIRouter(prefix="/api/workspaces/{workspace_id}/projects/{project_id}/mocks", tags=["mocks"])
public_router = APIRouter(tags=["mock-runtime"])

MAX_MOCKS_PER_PROJECT = 20


class HeaderIn(BaseModel):
    key: str = Field(max_length=128)
    value: str = Field(default="", max_length=2000)


class MockIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class MockPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    enabled: bool | None = None


class RouteIn(BaseModel):
    method: str = Field(default="GET", max_length=10)
    path: str = Field(min_length=1, max_length=500)
    status_code: int = Field(default=200, ge=100, le=599)
    headers: list[HeaderIn] = Field(default_factory=list, max_length=30)
    body: Any = None
    schema_: dict[str, Any] | None = Field(default=None, alias="schema")
    description: str = Field(default="", max_length=2000)
    enabled: bool = True

    model_config = {"populate_by_name": True}


class RoutePatch(BaseModel):
    method: str | None = Field(default=None, max_length=10)
    path: str | None = Field(default=None, min_length=1, max_length=500)
    status_code: int | None = Field(default=None, ge=100, le=599)
    headers: list[HeaderIn] | None = Field(default=None, max_length=30)
    body: Any = None
    schema_: dict[str, Any] | None = Field(default=None, alias="schema")
    description: str | None = Field(default=None, max_length=2000)
    enabled: bool | None = None
    position: int | None = Field(default=None, ge=0, le=100_000)

    model_config = {"populate_by_name": True}


class FromEndpointIn(BaseModel):
    endpoint_id: uuid.UUID
    status: str | None = Field(default=None, max_length=10)


def _base_url() -> str:
    return get_settings().public_base_url


def _validated(
    method: str,
    path: str,
    status_code: int,
    headers: list[dict[str, Any]],
    body: Any,
    schema: dict[str, Any] | None,
) -> str:
    method = method.upper()
    if method not in HTTP_METHODS or method == "HEAD":
        raise HTTPException(
            status_code=422,
            detail=f"Mock routes support {', '.join(m for m in HTTP_METHODS if m != 'HEAD')} (HEAD is answered by GET routes).",
        )
    problem = validate_path(path) or validate_headers(headers)
    if problem:
        raise HTTPException(status_code=422, detail=problem)
    if status_code in (204, 304) and body not in (None, ""):
        raise HTTPException(status_code=422, detail=f"A {status_code} response cannot have a body.")
    content_type = next(
        (str(h["value"]) for h in headers if str(h.get("key", "")).lower() == "content-type"),
        "application/json",
    )
    if content_type.startswith("text/plain") and body is not None and not isinstance(body, str):
        raise HTTPException(status_code=422, detail="A text/plain mock body must be a string.")
    size = len(json.dumps(body, ensure_ascii=False).encode("utf-8"))
    limit = get_settings().max_mock_body_bytes
    if size > limit:
        raise HTTPException(
            status_code=413, detail=f"The mock body is larger than the {limit // 1024} KB limit."
        )
    if schema is not None:
        if len(json.dumps(schema)) > 100_000:
            raise HTTPException(status_code=413, detail="The schema is too large.")
        problems = validate_schema(body, schema)
        if problems:
            raise HTTPException(
                status_code=422, detail="The body does not match the schema: " + "; ".join(problems[:5])
            )
    return method


def _mock(db: Session, pctx: ProjectContext, mock_id: uuid.UUID) -> MockServer:
    return get_in_project(db, MockServer, mock_id, pctx, "Mock server")


def _route(db: Session, mock: MockServer, route_id: uuid.UUID) -> MockRoute:
    route = db.scalar(select(MockRoute).where(MockRoute.id == route_id, MockRoute.mock_id == mock.id))
    if route is None:
        raise not_found("Mock route")
    return route


def _routes(db: Session, mock: MockServer) -> list[MockRoute]:
    return list(
        db.scalars(
            select(MockRoute)
            .where(MockRoute.mock_id == mock.id)
            .order_by(MockRoute.position, MockRoute.created_at)
        ).all()
    )


def _route_count(db: Session, mock: MockServer) -> int:
    count = db.scalar(select(func.count()).where(MockRoute.mock_id == mock.id)) or 0
    if count >= get_settings().max_mock_routes:
        raise HTTPException(
            status_code=409, detail=f"A mock server can have at most {get_settings().max_mock_routes} routes."
        )
    return count


# --------------------------------------------------------------------------- servers


@router.get("")
def list_mocks(
    pctx: ProjectContext = Depends(project_context), db: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    mocks = db.scalars(
        select(MockServer).where(MockServer.project_id == pctx.project_id).order_by(MockServer.created_at)
    ).all()
    counts: dict[uuid.UUID, int] = {}
    if mocks:
        rows = db.execute(
            select(MockRoute.mock_id, func.count())
            .where(MockRoute.mock_id.in_([m.id for m in mocks]))
            .group_by(MockRoute.mock_id)
        ).all()
        counts = {mock_id: count for mock_id, count in rows}
    return [{**mock_out(m, _base_url()), "route_count": counts.get(m.id, 0)} for m in mocks]


@router.post("", status_code=status.HTTP_201_CREATED)
def create_mock(
    body: MockIn, pctx: ProjectContext = Depends(project_role(Role.MEMBER)), db: Session = Depends(get_db)
) -> dict[str, Any]:
    count = db.scalar(select(func.count()).where(MockServer.project_id == pctx.project_id)) or 0
    if count >= MAX_MOCKS_PER_PROJECT:
        raise HTTPException(
            status_code=409, detail=f"A project can have at most {MAX_MOCKS_PER_PROJECT} mock servers."
        )
    mock = MockServer(
        workspace_id=pctx.workspace_id,
        project_id=pctx.project_id,
        name=body.name.strip(),
        slug=new_slug(),
        enabled=True,
    )
    db.add(mock)
    db.flush()
    audit.record(
        db, "mock.created", workspace_id=pctx.workspace_id, user_id=pctx.user.id, target_type="mock", target_id=mock.id,
        ip_address=pctx.ip,
    )  # fmt: skip
    db.commit()
    return mock_out(mock, _base_url(), [])


@router.get("/{mock_id}")
def get_mock(
    mock_id: uuid.UUID, pctx: ProjectContext = Depends(project_context), db: Session = Depends(get_db)
) -> dict[str, Any]:
    mock = _mock(db, pctx, mock_id)
    return mock_out(mock, _base_url(), _routes(db, mock))


@router.patch("/{mock_id}")
def update_mock(
    mock_id: uuid.UUID,
    body: MockPatch,
    pctx: ProjectContext = Depends(project_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    mock = _mock(db, pctx, mock_id)
    if body.name is not None:
        mock.name = body.name.strip()
    if body.enabled is not None:
        mock.enabled = body.enabled
    db.commit()
    return mock_out(mock, _base_url(), _routes(db, mock))


@router.post("/{mock_id}/rotate-url")
def rotate_url(
    mock_id: uuid.UUID,
    pctx: ProjectContext = Depends(project_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Give the mock a new unguessable URL; the old one stops answering."""
    mock = _mock(db, pctx, mock_id)
    mock.slug = new_slug()
    audit.record(
        db, "mock.url_rotated", workspace_id=pctx.workspace_id, user_id=pctx.user.id, target_type="mock", target_id=mock.id,
        ip_address=pctx.ip,
    )  # fmt: skip
    db.commit()
    return mock_out(mock, _base_url(), _routes(db, mock))


@router.delete("/{mock_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_mock(
    mock_id: uuid.UUID,
    pctx: ProjectContext = Depends(project_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> None:
    mock = _mock(db, pctx, mock_id)
    audit.record(
        db, "mock.deleted", workspace_id=pctx.workspace_id, user_id=pctx.user.id, target_type="mock", target_id=mock.id,
        details={"name": mock.name}, ip_address=pctx.ip,
    )  # fmt: skip
    db.delete(mock)
    db.commit()


@router.post("/{mock_id}/environment", status_code=status.HTTP_201_CREATED)
def environment_for_mock(
    mock_id: uuid.UUID,
    pctx: ProjectContext = Depends(project_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Create an environment whose baseUrl points at this mock, so saved requests can run against it."""
    mock = _mock(db, pctx, mock_id)
    count = db.scalar(select(func.count()).where(Environment.project_id == pctx.project_id)) or 0
    if count >= MAX_ENVIRONMENTS:
        raise HTTPException(
            status_code=409, detail=f"A project can have at most {MAX_ENVIRONMENTS} environments."
        )
    env = Environment(
        workspace_id=pctx.workspace_id, project_id=pctx.project_id, name=f"Mock: {mock.name}"[:120],
        variables=[{"name": "baseUrl", "value": mock_url(_base_url(), mock.slug), "secret": False}],
    )  # fmt: skip
    db.add(env)
    db.commit()
    return environment_out(env)


# --------------------------------------------------------------------------- routes


@router.post("/{mock_id}/routes", status_code=status.HTTP_201_CREATED)
def create_route(
    mock_id: uuid.UUID,
    body: RouteIn,
    pctx: ProjectContext = Depends(project_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    mock = _mock(db, pctx, mock_id)
    position = _route_count(db, mock)
    headers = [h.model_dump() for h in body.headers]
    method = _validated(body.method, body.path, body.status_code, headers, body.body, body.schema_)
    route = MockRoute(
        workspace_id=pctx.workspace_id, mock_id=mock.id, method=method, path=body.path, status_code=body.status_code,
        headers=headers, body=body.body, schema=body.schema_, description=body.description.strip(),
        enabled=body.enabled, position=position,
    )  # fmt: skip
    db.add(route)
    db.commit()
    return route_out(route)


@router.patch("/{mock_id}/routes/{route_id}")
def update_route(
    mock_id: uuid.UUID,
    route_id: uuid.UUID,
    body: RoutePatch,
    pctx: ProjectContext = Depends(project_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    mock = _mock(db, pctx, mock_id)
    route = _route(db, mock, route_id)
    fields = body.model_fields_set
    method = body.method if body.method is not None else route.method
    path = body.path if body.path is not None else route.path
    status_code = body.status_code if body.status_code is not None else route.status_code
    headers = [h.model_dump() for h in body.headers] if body.headers is not None else route.headers
    new_body = body.body if "body" in fields else route.body
    schema = body.schema_ if "schema_" in fields else route.schema
    route.method = _validated(method, path, status_code, headers, new_body, schema)
    route.path, route.status_code, route.headers, route.body, route.schema = (
        path,
        status_code,
        headers,
        new_body,
        schema,
    )
    if body.description is not None:
        route.description = body.description.strip()
    if body.enabled is not None:
        route.enabled = body.enabled
    if body.position is not None:
        route.position = body.position
    db.commit()
    return route_out(route)


@router.delete("/{mock_id}/routes/{route_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_route(
    mock_id: uuid.UUID,
    route_id: uuid.UUID,
    pctx: ProjectContext = Depends(project_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> None:
    mock = _mock(db, pctx, mock_id)
    db.delete(_route(db, mock, route_id))
    db.commit()


@router.post("/{mock_id}/routes/from-endpoint", status_code=status.HTTP_201_CREATED)
def route_from_endpoint(
    mock_id: uuid.UUID,
    body: FromEndpointIn,
    pctx: ProjectContext = Depends(project_role(Role.MEMBER)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """A route whose body is the documented example (or one built from the response schema)."""
    mock = _mock(db, pctx, mock_id)
    position = _route_count(db, mock)
    ep = get_in_project(db, Endpoint, body.endpoint_id, pctx, "Endpoint")
    spec = db.get(ApiSpec, ep.spec_id)
    doc = spec.document if spec else {}
    candidates = [r for r in ep.responses if r["status"] != "default"]
    if body.status:
        candidates = [r for r in ep.responses if r["status"] == body.status]
    else:
        candidates = sorted(candidates, key=lambda r: (not r["status"].startswith("2"), r["status"]))
    if not candidates:
        raise HTTPException(
            status_code=422, detail="The specification documents no matching response for this endpoint."
        )
    response = candidates[0]
    status_text = response["status"]
    status_code = int(status_text) if status_text.isdigit() else int(status_text[0]) * 100
    notes: list[str] = []
    if not status_text.isdigit():
        notes.append(f"The specification documents a '{status_text}' range; the mock uses {status_code}.")
    media = next((m for m in response.get("content", []) if "json" in m["media_type"]), None)
    mock_body: Any = None
    if media is not None and status_code not in (204, 304):
        if media.get("example") is not None:
            mock_body = media["example"]
            notes.append("Body taken from the documented example.")
        elif media.get("examples"):
            mock_body = media["examples"][0].get("value")
            notes.append("Body taken from the first documented example.")
        else:
            mock_body = example_from_schema(doc, media.get("schema"))
            notes.append("Body built from the response schema (no documented example). Review it.")
        if media.get("schema") and spec is not None:
            problems = validate_schema(
                mock_body,
                media["schema"],
                document=doc,
                version=spec.spec_version,
                cache_key=f"{spec.id}:{spec.sha256}",
            )
            if problems:
                notes.append("The generated body does not fully match the schema: " + "; ".join(problems[:3]))
    elif response.get("content"):
        notes.append("Only non-JSON content is documented; the mock returns no body.")
    path = ep.path
    if validate_path(path):
        raise HTTPException(
            status_code=422, detail=f"The endpoint path '{path[:80]}' cannot be used as a mock route path."
        )
    headers = [{"key": "Content-Type", "value": "application/json"}] if mock_body is not None else []
    method = _validated(
        ep.method if ep.method != "HEAD" else "GET", path, status_code, headers, mock_body, None
    )
    route = MockRoute(
        workspace_id=pctx.workspace_id, mock_id=mock.id, method=method, path=path, status_code=status_code,
        headers=headers, body=mock_body, schema=None,
        description=f"From the specification: {ep.method} {ep.path} -> {status_text}"[:2000], enabled=True, position=position,
    )  # fmt: skip
    db.add(route)
    db.commit()
    return {**route_out(route), "notes": notes}


# --------------------------------------------------------------------------- public runtime


@public_router.api_route(
    "/mock/{slug}/{path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
    include_in_schema=False,
)
@public_router.api_route(
    "/mock/{slug}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
    include_in_schema=False,
)
def serve_mock(slug: str, request: Request, path: str = "", db: Session = Depends(get_db)) -> Response:
    """Answer from stored routes only. Request bodies are ignored and never evaluated."""
    s = get_settings()
    enforce(
        request, "mock-ip", limit=s.mock_requests_per_minute, window_seconds=60, subject=client_ip(request)
    )
    enforce(request, "mock-slug", limit=s.mock_requests_per_minute * 5, window_seconds=60, subject=slug[:64])
    if len(slug) > 64:
        return Response(status_code=404)
    reply = find_reply(db, slug, request.method, "/" + path)
    if reply is None:
        return Response(
            content=b'{"error":"Mock server not found or disabled."}',
            status_code=404,
            media_type="application/json",
            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
        )
    body = b"" if request.method == "HEAD" else reply.body
    response = Response(content=body, status_code=reply.status_code)
    for key, value in reply.headers:
        response.headers[key] = value
    return response
