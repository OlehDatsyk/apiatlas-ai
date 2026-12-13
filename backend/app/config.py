"""Application settings, loaded from environment variables (and an optional .env file).

Nothing here is a secret by default: every key, password and token comes from the environment.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Refused when APP_ENV=production (see _checks).
DEV_JWT_SECRET = "dev-only-insecure-secret-change-me-0123456789"  # noqa: S105

AIProviderName = Literal["auto", "none", "openai", "anthropic", "gemini"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "APIAtlas AI"
    app_env: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"
    run_migrations_on_start: bool = False

    # Database
    database_url: str = "postgresql+psycopg://apiatlas:apiatlas@127.0.0.1:5466/apiatlas"
    db_pool_size: int = 5
    db_max_overflow: int = 5

    # Auth
    jwt_secret_key: str = DEV_JWT_SECRET
    # Key for encrypting secrets at rest (environment secrets, saved auth). Defaults to one derived from
    # JWT_SECRET_KEY.
    secrets_encryption_key: str | None = None
    access_token_minutes: int = 15
    refresh_token_days: int = 14
    registration_enabled: bool = True
    cookie_secure: bool | None = None

    # URLs / CORS
    frontend_url: str = "http://localhost:5173"
    backend_url: str = "http://localhost:8000"
    cors_origins: str = ""
    frontend_dist: str | None = None
    render_external_url: str | None = None

    # ---- Outbound HTTP request engine (see SECURITY.md) ----
    # Hosts the operator authorises even when they resolve to private addresses (comma-separated).
    # Example for local development: "localhost,127.0.0.1,host.docker.internal". Keep empty on public servers.
    target_allowlist: str = ""
    # Allow loopback/private addresses (development only; ignored when APP_ENV=production).
    # Cloud metadata and link-local addresses are always blocked.
    allow_private_targets: bool = False
    # Which public hosts may be requested at all. "any_public": every public host (private ones stay blocked).
    # "allowlist": only OUTBOUND_ALLOWED_HOSTS (plus TARGET_ALLOWLIST and this server's own mock APIs), so a
    # public deployment with open registration is not a general-purpose proxy. Entries are host names;
    # "*.example.com" matches sub-domains of example.com.
    outbound_mode: Literal["any_public", "allowlist"] = "any_public"
    outbound_allowed_hosts: str = ""
    request_timeout_default_ms: int = Field(default=15_000, ge=500, le=120_000)
    request_timeout_max_ms: int = Field(default=30_000, ge=1_000, le=300_000)
    max_response_bytes: int = Field(default=5 * 1024 * 1024, ge=1024, le=100 * 1024 * 1024)
    max_request_body_bytes: int = Field(default=1024 * 1024, ge=1024, le=20 * 1024 * 1024)
    max_redirects: int = Field(default=5, ge=0, le=20)
    max_concurrent_requests: int = Field(default=16, ge=1, le=256)
    requests_per_minute_per_workspace: int = Field(default=120, ge=1)
    requests_per_minute_per_user: int = Field(default=60, ge=1)
    # Stored history keeps at most this much of each response body (bytes) and this many entries per project.
    history_body_bytes: int = Field(default=64 * 1024, ge=0, le=1024 * 1024)
    history_max_entries: int = Field(default=500, ge=10, le=100_000)

    # Test runs
    max_tests_per_run: int = Field(default=50, ge=1, le=1000)
    run_deadline_seconds: int = Field(default=120, ge=5, le=3600)

    # OpenAPI import
    max_spec_bytes: int = Field(default=5 * 1024 * 1024, ge=10_000, le=50 * 1024 * 1024)
    max_endpoints_per_spec: int = Field(default=3000, ge=10, le=50_000)
    max_specs_per_project: int = 20

    # Mock APIs
    mock_requests_per_minute: int = Field(default=120, ge=1)
    max_mock_routes: int = 200
    max_mock_body_bytes: int = Field(default=256 * 1024, ge=1024, le=5 * 1024 * 1024)

    # AI. "auto" uses the first provider with a key; "none" disables AI (rule-based features still work).
    ai_provider: AIProviderName = "auto"
    openai_api_key: str | None = None
    openai_model: str = "gpt-4.1-mini"
    anthropic_api_key: str | None = None
    anthropic_model: str = "claude-opus-5-5"
    # Server-side refusal fallback: if the model declines, the API retries on a fallback model in the same call.
    anthropic_refusal_fallback: bool = True
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-2.5-flash"
    ai_timeout_seconds: float = 90.0
    ai_max_retries: int = 2
    ai_max_output_tokens: int = 6000
    ai_max_input_chars: int = 24_000
    ai_requests_per_day_per_workspace: int = 50

    # Usage limits (per workspace)
    max_projects_per_workspace: int = 50
    max_members_per_workspace: int = 25

    rate_limit_enabled: bool = True

    @field_validator("database_url")
    @classmethod
    def _normalise_db_url(cls, value: str) -> str:
        for prefix in ("postgres://", "postgresql://"):
            if value.startswith(prefix):
                return "postgresql+psycopg://" + value[len(prefix) :]
        return value

    @model_validator(mode="after")
    def _render_defaults(self) -> Settings:
        if self.render_external_url:
            url = self.render_external_url.rstrip("/")
            if "frontend_url" not in self.model_fields_set:
                self.frontend_url = url
            if "backend_url" not in self.model_fields_set:
                self.backend_url = url
        return self

    @model_validator(mode="after")
    def _checks(self) -> Settings:
        if self.app_env == "production":
            if self.jwt_secret_key == DEV_JWT_SECRET or len(self.jwt_secret_key) < 32:
                raise ValueError("JWT_SECRET_KEY must be set to a random value of at least 32 characters")
        if self.request_timeout_default_ms > self.request_timeout_max_ms:
            self.request_timeout_default_ms = self.request_timeout_max_ms
        return self

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def allowlisted_hosts(self) -> set[str]:
        return {h.strip().lower().rstrip(".") for h in self.target_allowlist.split(",") if h.strip()}

    @property
    def outbound_hosts(self) -> list[str]:
        return sorted(
            {h.strip().lower().rstrip(".") for h in self.outbound_allowed_hosts.split(",") if h.strip()}
        )

    def outbound_host_allowed(self, host: str) -> bool:
        """Whether OUTBOUND_MODE permits requests to ``host`` (address checks still apply afterwards)."""
        if self.outbound_mode == "any_public":
            return True
        host = host.lower().rstrip(".")
        if host in self.allowlisted_hosts:
            return True
        for entry in self.outbound_hosts:
            if entry.startswith("*."):
                if host.endswith(entry[1:]) and host != entry[2:]:
                    return True
            elif host == entry:
                return True
        return False

    @property
    def secure_cookies(self) -> bool:
        if self.cookie_secure is not None:
            return self.cookie_secure
        return self.is_production or self.backend_url.startswith("https://")

    @property
    def allowed_origins(self) -> list[str]:
        origins = {self.frontend_url.rstrip("/")}
        origins.update(o.strip().rstrip("/") for o in self.cors_origins.split(",") if o.strip())
        return sorted(o for o in origins if o)

    @property
    def public_base_url(self) -> str:
        """Where this server is reachable (used for mock URLs)."""
        return self.backend_url.rstrip("/")


@lru_cache
def get_settings() -> Settings:
    return Settings()
