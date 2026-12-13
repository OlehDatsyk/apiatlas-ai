"""Test fixtures.

Tests run against a real PostgreSQL database (TEST_DATABASE_URL). They never reach the internet:

* the request engine's transport is replaced by ``httpx.MockTransport`` (``api_server`` routes by Host header);
* DNS is replaced by ``fake_dns`` wherever a host name is resolved;
* OpenAI and Gemini go through ``httpx.MockTransport`` fakes and the Anthropic client is a scripted fake.

Tests marked ``local_server`` start a real HTTP server on 127.0.0.1 (allow-listed for that test only) to exercise
real sockets: streaming limits, slow responses and connection failures.
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Callable, Iterator
from typing import Any

import pytest

TEST_DB = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+psycopg://apiatlas:apiatlas@127.0.0.1:5466/apiatlas_test"
)
os.environ.update(
    {
        "APP_ENV": "test",
        "DATABASE_URL": TEST_DB,
        "JWT_SECRET_KEY": "test-secret-key-that-is-long-enough-for-hs256-0123456789",
        "SECRETS_ENCRYPTION_KEY": "",
        "OPENAI_API_KEY": "",
        "ANTHROPIC_API_KEY": "",
        "GEMINI_API_KEY": "",
        "AI_PROVIDER": "auto",
        "FRONTEND_DIST": "",
        "TARGET_ALLOWLIST": "",
        "ALLOW_PRIVATE_TARGETS": "false",
        "OUTBOUND_MODE": "any_public",
        "OUTBOUND_ALLOWED_HOSTS": "",
        "FRONTEND_URL": "http://localhost:5173",
        "BACKEND_URL": "http://localhost:8000",
        "RENDER_EXTERNAL_URL": "",
    }
)

import httpx  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.ratelimit import limiter  # noqa: E402

PUBLIC_IP = "93.184.216.34"


def _ensure_database() -> None:
    url = make_url(TEST_DB)
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        exists = conn.scalar(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": url.database})
        if not exists:
            conn.execute(text(f'CREATE DATABASE "{url.database}"'))
    admin.dispose()


@pytest.fixture(scope="session", autouse=True)
def database() -> Iterator[None]:
    get_settings.cache_clear()
    _ensure_database()
    from alembic import command
    from alembic.config import Config

    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cfg = Config(os.path.join(here, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(here, "alembic"))
    cfg.attributes["skip_logging"] = True
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    yield


def _no_network(request: httpx.Request) -> httpx.Response:
    raise AssertionError(f"Unexpected outbound request in a test: {request.method} {request.url}")


def _forbidden_anthropic_client(*_a: Any) -> Any:
    raise AssertionError("A test tried to create a real Anthropic client. Use the fake_anthropic fixture.")


def _no_dns(host: str, port: int) -> list[str]:
    raise AssertionError(f"Unexpected DNS lookup in a test: {host}. Use the fake_dns fixture.")


@pytest.fixture(autouse=True)
def clean_db(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    from app import models
    from app.ai import providers
    from app.db import get_engine
    from app.engine import engine, netguard

    tables = ", ".join(t.name for t in models.Base.metadata.sorted_tables)
    with get_engine().begin() as conn:
        conn.execute(text(f"TRUNCATE {tables} CASCADE"))
    limiter.reset()
    get_settings.cache_clear()
    providers.set_http_transport(httpx.MockTransport(_no_network))
    monkeypatch.setattr(providers, "_sleep", lambda _s: None)
    monkeypatch.setattr(providers, "anthropic_client_factory", _forbidden_anthropic_client)
    monkeypatch.setattr(engine, "transport_factory", lambda: httpx.MockTransport(_no_network))
    monkeypatch.setattr(netguard, "resolve", _no_dns)
    yield
    providers.set_http_transport(None)
    get_settings.cache_clear()


@pytest.fixture
def settings_env(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    """Change settings for one test: settings_env(AI_PROVIDER="none")."""

    def apply(**values: str) -> None:
        for k, v in values.items():
            monkeypatch.setenv(k, v)
        get_settings.cache_clear()

    return apply


@pytest.fixture
def fake_dns(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[str]]:
    """Map host names to addresses without real DNS: fake_dns["api.example.com"] = ["93.184.216.34"]."""
    from app.engine import netguard

    table: dict[str, list[str]] = {}
    lookups: list[str] = []

    def resolve(host: str, port: int) -> list[str]:
        lookups.append(host)
        if host in table:
            return table[host]
        raise netguard.TargetError(f"The host {host} could not be resolved.")

    monkeypatch.setattr(netguard, "resolve", resolve)
    table["__lookups__"] = lookups  # type: ignore[assignment]
    return table


class FakeServer:
    """In-memory HTTP servers, routed by the Host header the engine sends.

    ``routes[(host, method, path)]`` is a response, or a callable taking the ``httpx.Request``. Every request seen
    is kept in ``requests`` (with the pinned URL the engine actually used)."""

    def __init__(self) -> None:
        self.routes: dict[tuple[str, str, str], Any] = {}
        self.requests: list[httpx.Request] = []

    def add(self, host: str, method: str, path: str, response: Any) -> None:
        self.routes[(host, method.upper(), path)] = response

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        host = request.headers.get("host", "")
        key = (host, request.method, request.url.path)
        handler = self.routes.get(key)
        if handler is None:
            return httpx.Response(
                404, json={"error": "no fake route", "host": host, "path": request.url.path}
            )
        if callable(handler):
            result = handler(request)
            if isinstance(result, BaseException):
                raise result
            return result
        return handler

    @property
    def last(self) -> httpx.Request:
        return self.requests[-1]


@pytest.fixture
def api_server(monkeypatch: pytest.MonkeyPatch, fake_dns: dict[str, list[str]]) -> FakeServer:
    """A fake upstream API. ``api.example.com`` and ``other.example.org`` resolve to a public address."""
    from app.engine import engine

    server = FakeServer()
    fake_dns["api.example.com"] = [PUBLIC_IP]
    fake_dns["other.example.org"] = ["93.184.216.35"]
    monkeypatch.setattr(engine, "transport_factory", lambda: httpx.MockTransport(server))
    return server


@pytest.fixture
def client() -> Iterator[TestClient]:
    from app.main import create_app

    with TestClient(create_app()) as c:
        yield c


# --------------------------------------------------------------------------- AI fakes


class _Block:
    def __init__(self, text_value: str) -> None:
        self.type = "text"
        self.text = text_value


class _Message:
    def __init__(self, text_value: str, stop_reason: str = "end_turn") -> None:
        self.content = [_Block(text_value)]
        self.stop_reason = stop_reason
        self.model = "claude-opus-5-5"


class FakeAnthropic:
    """Scripted stand-in for ``anthropic.Anthropic``. ``script`` items are dicts (returned as JSON text),
    (text, stop_reason) tuples, exceptions, or callables taking the request kwargs. The last item repeats."""

    def __init__(self) -> None:
        self.script: list[Any] = [{}]
        self.calls: list[dict[str, Any]] = []
        outer = self

        class _Messages:
            def create(self, **kwargs: Any) -> _Message:
                return outer._create(kwargs)

        class _Beta:
            messages = _Messages()

        self.messages = _Messages()
        self.beta = _Beta()

    def set(self, *items: Any) -> None:
        self.script = list(items)

    def factory(self, api_key: str, timeout: float, max_retries: int) -> FakeAnthropic:
        return self

    def _create(self, kwargs: dict[str, Any]) -> _Message:
        self.calls.append(kwargs)
        item = self.script[min(len(self.calls) - 1, len(self.script) - 1)]
        if callable(item) and not isinstance(item, type):
            item = item(kwargs)
        if isinstance(item, BaseException):
            raise item
        if isinstance(item, tuple):
            return _Message(item[0], item[1])
        if isinstance(item, dict):
            return _Message(json.dumps(item))
        return _Message(str(item))

    def user_prompt(self, i: int = -1) -> str:
        return str(self.calls[i]["messages"][0]["content"])


@pytest.fixture
def fake_anthropic(monkeypatch: pytest.MonkeyPatch, settings_env: Callable[..., None]) -> FakeAnthropic:
    from app.ai import providers

    fake = FakeAnthropic()
    monkeypatch.setattr(providers, "anthropic_client_factory", fake.factory)
    settings_env(ANTHROPIC_API_KEY="test-dummy-anthropic-key", AI_PROVIDER="anthropic")
    return fake


class HttpRecorder:
    """httpx.MockTransport handler. ``responses`` items: (status, json|text) tuples or exceptions; the last
    repeats."""

    def __init__(self) -> None:
        self.responses: list[Any] = []
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        item = self.responses[min(len(self.requests) - 1, len(self.responses) - 1)]
        if isinstance(item, BaseException):
            raise item
        status, body = item
        if isinstance(body, str):
            return httpx.Response(status, text=body)
        return httpx.Response(status, json=body)


@pytest.fixture
def http_ai() -> HttpRecorder:
    from app.ai import providers

    rec = HttpRecorder()
    providers.set_http_transport(httpx.MockTransport(rec))
    return rec


# --------------------------------------------------------------------------- accounts


class Account:
    def __init__(self, client: TestClient, email: str, token: str, workspace_id: str, user_id: str) -> None:
        self.client = client
        self.email = email
        self.token = token
        self.workspace_id = workspace_id
        self.user_id = user_id

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    def url(self, path: str) -> str:
        return f"/api/workspaces/{self.workspace_id}{path}"

    def get(self, path: str, **kw: Any) -> Any:
        return self.client.get(self.url(path), headers=self.headers, **kw)

    def post(self, path: str, **kw: Any) -> Any:
        return self.client.post(self.url(path), headers=self.headers, **kw)

    def put(self, path: str, **kw: Any) -> Any:
        return self.client.put(self.url(path), headers=self.headers, **kw)

    def patch(self, path: str, **kw: Any) -> Any:
        return self.client.patch(self.url(path), headers=self.headers, **kw)

    def delete(self, path: str, **kw: Any) -> Any:
        return self.client.request("DELETE", self.url(path), headers=self.headers, **kw)

    # helpers -------------------------------------------------------------
    def project(self, name: str = "Shop API", **fields: Any) -> dict[str, Any]:
        r = self.post("/projects", json={"name": name, **fields})
        assert r.status_code == 201, r.text
        return dict(r.json())

    def p(self, project: dict[str, Any], path: str) -> str:
        return f"/projects/{project['id']}{path}"

    def import_spec(
        self, project: dict[str, Any], content: str | dict[str, Any], name: str = "", expect: int = 201
    ) -> dict[str, Any]:
        text_value = content if isinstance(content, str) else json.dumps(content)
        r = self.post(self.p(project, "/specs"), json={"name": name, "content": text_value})
        assert r.status_code == expect, r.text
        return dict(r.json())

    def execute(self, project: dict[str, Any], expect: int = 200, **request: Any) -> dict[str, Any]:
        body = {"request": request}
        for key in ("environment_id", "saved_request_id"):
            if key in request:
                body[key] = request.pop(key)
        r = self.post(self.p(project, "/execute"), json=body)
        assert r.status_code == expect, r.text
        return dict(r.json())

    def environment(
        self, project: dict[str, Any], variables: list[dict[str, Any]], name: str = "Dev"
    ) -> dict[str, Any]:
        r = self.post(self.p(project, "/environments"), json={"name": name, "variables": variables})
        assert r.status_code == 201, r.text
        return dict(r.json())


STRONG_PASSWORD = "Correct-Horse-42"


@pytest.fixture
def make_account(client: TestClient) -> Callable[..., Account]:
    def factory(email: str | None = None, password: str = STRONG_PASSWORD) -> Account:
        email = email or f"user-{uuid.uuid4().hex[:8]}@example.com"
        response = client.post(
            "/api/auth/register", json={"email": email, "password": password, "full_name": "Test User"}
        )
        assert response.status_code == 201, response.text
        token = response.json()["access_token"]
        me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).json()
        return Account(client, email, token, str(me["workspaces"][0]["id"]), str(me["user"]["id"]))

    return factory


@pytest.fixture
def account(make_account: Callable[..., Account]) -> Account:
    return make_account()


def add_member(owner: Account, member: Account, role: str) -> str:
    response = owner.post("/members", json={"email": member.email, "role": role})
    assert response.status_code == 201, response.text
    return str(next(m["id"] for m in response.json() if m["email"] == member.email))


def as_member(owner: Account, member: Account) -> Account:
    """The member acting inside the owner's workspace."""
    return Account(member.client, member.email, member.token, owner.workspace_id, member.user_id)


# --------------------------------------------------------------------------- sample specifications

PETSTORE_30: dict[str, Any] = {
    "openapi": "3.0.3",
    "info": {"title": "Pet Store", "version": "1.2.0", "description": "Sample pets API."},
    "servers": [{"url": "https://api.example.com/v1"}],
    "tags": [{"name": "pets", "description": "Pet operations"}],
    "components": {
        "securitySchemes": {
            "bearerAuth": {"type": "http", "scheme": "bearer"},
            "apiKey": {"type": "apiKey", "in": "header", "name": "X-API-Key"},
        },
        "schemas": {
            "Pet": {
                "type": "object",
                "required": ["id", "name"],
                "properties": {
                    "id": {"type": "integer", "example": 7},
                    "name": {"type": "string", "example": "Rex"},
                    "tag": {"type": "string", "nullable": True},
                    "owner": {"$ref": "#/components/schemas/Owner"},
                },
            },
            "Owner": {"type": "object", "properties": {"email": {"type": "string", "format": "email"}}},
            "NewPet": {
                "type": "object",
                "required": ["name"],
                "properties": {"name": {"type": "string", "minLength": 1}, "tag": {"type": "string"}},
            },
            "Error": {
                "type": "object",
                "required": ["message"],
                "properties": {"message": {"type": "string"}},
            },
        },
    },
    "security": [{"bearerAuth": []}],
    "paths": {
        "/pets": {
            "get": {
                "operationId": "listPets",
                "summary": "List pets",
                "tags": ["pets"],
                "parameters": [
                    {
                        "name": "limit",
                        "in": "query",
                        "required": False,
                        "schema": {"type": "integer", "maximum": 100},
                    }
                ],
                "responses": {
                    "200": {
                        "description": "A list of pets",
                        "content": {
                            "application/json": {
                                "schema": {"type": "array", "items": {"$ref": "#/components/schemas/Pet"}}
                            }
                        },
                    },
                    "401": {"description": "Unauthorised"},
                },
            },
            "post": {
                "operationId": "createPet",
                "summary": "Create a pet",
                "tags": ["pets"],
                "requestBody": {
                    "required": True,
                    "content": {"application/json": {"schema": {"$ref": "#/components/schemas/NewPet"}}},
                },
                "responses": {
                    "201": {
                        "description": "Created",
                        "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Pet"}}},
                    },
                    "422": {
                        "description": "Invalid",
                        "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Error"}}},
                    },
                },
            },
        },
        "/pets/{petId}": {
            "parameters": [{"name": "petId", "in": "path", "required": True, "schema": {"type": "integer"}}],
            "get": {
                "operationId": "getPet",
                "summary": "Get a pet",
                "tags": ["pets"],
                "responses": {
                    "200": {
                        "description": "The pet",
                        "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Pet"}}},
                    },
                    "404": {"description": "Not found"},
                },
            },
            "delete": {
                "operationId": "deletePet",
                "summary": "Delete a pet",
                "tags": ["pets"],
                "security": [{"apiKey": []}],
                "responses": {"204": {"description": "Deleted"}},
            },
        },
        "/health": {
            "get": {
                "operationId": "health",
                "summary": "Health",
                "security": [],
                "responses": {"200": {"description": "OK"}},
            }
        },
    },
}
