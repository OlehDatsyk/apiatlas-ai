"""The request definition shared by saved requests, tests and the request builder.

``{{name}}`` placeholders are replaced with environment variables just before sending. Secret values are
decrypted only for that moment and are redacted from everything that is stored or returned.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from app.services import crypto

HTTP_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS")
Method = Literal["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]
BodyMode = Literal["none", "json", "text", "xml", "form_urlencoded", "multipart"]
AuthType = Literal["none", "bearer", "basic", "api_key"]
# Shown instead of a stored credential. Sending it back means "keep the stored value".
MASK = "********"
_VAR = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_.\-]{0,63})\s*\}\}")
# Headers the engine controls itself. Users cannot set them (request smuggling, proxy and host tricks).
FORBIDDEN_HEADERS = frozenset(
    {
        "host", "content-length", "transfer-encoding", "connection", "keep-alive", "upgrade", "te", "trailer",
        "proxy-authorization", "proxy-connection", "proxy-authenticate", "expect",
    }
)  # fmt: skip
_HEADER_NAME = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]{1,128}$")


class KeyValue(BaseModel):
    key: str = Field(default="", max_length=256)
    value: str = Field(default="", max_length=8192)
    enabled: bool = True


class Body(BaseModel):
    mode: BodyMode = "none"
    raw: str = Field(default="", max_length=20 * 1024 * 1024)
    form: list[KeyValue] = Field(default_factory=list, max_length=200)


class Auth(BaseModel):
    type: AuthType = "none"
    token: str = Field(default="", max_length=8192)
    username: str = Field(default="", max_length=512)
    password: str = Field(default="", max_length=2048)
    key_name: str = Field(default="", max_length=256)
    key_value: str = Field(default="", max_length=8192)
    location: Literal["header", "query"] = "header"


SECRET_AUTH_FIELDS = ("token", "password", "key_value")


class RequestSpec(BaseModel):
    method: Method = "GET"
    url: str = Field(default="", max_length=4000)
    query: list[KeyValue] = Field(default_factory=list, max_length=200)
    headers: list[KeyValue] = Field(default_factory=list, max_length=100)
    body: Body = Field(default_factory=Body)
    auth: Auth = Field(default_factory=Auth)
    timeout_ms: int | None = Field(default=None, ge=100, le=600_000)
    follow_redirects: bool = True

    @field_validator("method", mode="before")
    @classmethod
    def _upper(cls, value: Any) -> Any:
        return value.upper() if isinstance(value, str) else value


# --------------------------------------------------------------------------- storage helpers


def encrypt_auth(new: Auth, previous: dict[str, Any] | None = None) -> dict[str, Any]:
    """Auth as stored: credential fields encrypted. ``MASK`` keeps the previously stored value."""
    previous = previous or {}
    out = new.model_dump()
    for name in SECRET_AUTH_FIELDS:
        value = out.get(name) or ""
        if value == MASK:
            out[name] = previous.get(name, "")
        elif value:
            out[name] = crypto.encrypt(value)
    return out


def store_request(spec: RequestSpec, previous: dict[str, Any] | None = None) -> dict[str, Any]:
    data = spec.model_dump()
    data["auth"] = encrypt_auth(spec.auth, (previous or {}).get("auth"))
    return data


def masked_request(stored: dict[str, Any]) -> dict[str, Any]:
    """The stored request as the API returns it: credentials replaced by ``MASK``."""
    data = RequestSpec.model_validate({**stored, "auth": {}}).model_dump()
    auth = dict(stored.get("auth") or {})
    for name in SECRET_AUTH_FIELDS:
        if auth.get(name):
            auth[name] = MASK
    data["auth"] = Auth.model_validate(auth).model_dump()
    return data


def decrypted_auth(stored_auth: dict[str, Any] | None) -> Auth:
    auth = dict(stored_auth or {})
    for name in SECRET_AUTH_FIELDS:
        value = auth.get(name) or ""
        if isinstance(value, str) and value.startswith(crypto.PREFIX):
            auth[name] = crypto.decrypt(value) or ""
    return Auth.model_validate(auth)


def resolve_masked(spec: RequestSpec, stored: dict[str, Any] | None) -> RequestSpec:
    """Replace ``MASK`` credentials in an edited request with the stored (decrypted) values."""
    if not any(getattr(spec.auth, f) == MASK for f in SECRET_AUTH_FIELDS):
        return spec
    real = decrypted_auth((stored or {}).get("auth"))
    auth = spec.auth.model_copy()
    for name in SECRET_AUTH_FIELDS:
        if getattr(auth, name) == MASK:
            setattr(auth, name, getattr(real, name))
    return spec.model_copy(update={"auth": auth})


# --------------------------------------------------------------------------- variables


class Variables:
    """Environment variables for one execution, remembering which values are secret."""

    def __init__(self, values: dict[str, str] | None = None, secret_names: set[str] | None = None) -> None:
        self.values = dict(values or {})
        self.secret_names = set(secret_names or set())
        self.unresolved: set[str] = set()
        self.used_secrets: set[str] = set()

    def substitute(self, text: str) -> str:
        if "{{" not in text:
            return text

        def repl(match: re.Match[str]) -> str:
            name = match.group(1)
            if name in self.values:
                if name in self.secret_names:
                    self.used_secrets.add(name)
                return self.values[name]
            self.unresolved.add(name)
            return match.group(0)

        return _VAR.sub(repl, text)

    @property
    def secret_values(self) -> list[str]:
        return [self.values[n] for n in self.secret_names if self.values.get(n)]


def environment_variables(variables: list[dict[str, Any]]) -> Variables:
    values: dict[str, str] = {}
    secret: set[str] = set()
    for var in variables or []:
        name = str(var.get("name") or "").strip()
        if not name:
            continue
        value = str(var.get("value") or "")
        if var.get("secret"):
            secret.add(name)
            value = crypto.decrypt(value) or "" if value.startswith(crypto.PREFIX) else value
        values[name] = value
    return Variables(values, secret)


def validate_header_name(name: str) -> str | None:
    if not _HEADER_NAME.match(name):
        return f"'{name[:40]}' is not a valid header name."
    if name.lower() in FORBIDDEN_HEADERS or name.lower().startswith("proxy-"):
        return f"The {name} header is set by APIAtlas itself and cannot be overridden."
    return None
