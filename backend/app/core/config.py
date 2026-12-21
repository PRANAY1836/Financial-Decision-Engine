"""Application configuration loaded from environment variables (fail-closed).

Values come from the process environment and, for local development, from the
repository-root ``.env`` file. Missing required values, wildcard CORS origins
and non-PostgreSQL database URLs are rejected at startup.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from sqlalchemy.engine import URL, make_url

REPO_ROOT = Path(__file__).resolve().parents[3]
ROOT_ENV_FILE = REPO_ROOT / ".env"

AppEnv = Literal["local", "test", "staging", "production"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR"]

_POSTGRES_DRIVERNAMES = {"postgres", "postgresql", "postgresql+psycopg"}
_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


def normalize_database_url(raw: str) -> str:
    """Validate a PostgreSQL URL and force the psycopg 3 driver.

    Accepts ``postgres://``, ``postgresql://`` and ``postgresql+psycopg://``.
    Anything else (SQLite, other drivers, garbage) is rejected
    (Architecture v1.3: PostgreSQL 16 only).
    The returned string is safe to use; it is never logged with its password.
    """
    try:
        url = make_url(raw.strip())
    except Exception as exc:  # sqlalchemy raises ArgumentError with the raw value
        raise ValueError("is not a valid database URL") from exc
    if url.drivername not in _POSTGRES_DRIVERNAMES:
        raise ValueError("must be a PostgreSQL URL (postgresql+psycopg://...)")
    if not url.host or not url.username or not url.database:
        raise ValueError("must include user, host and database name")
    url = url.set(drivername="postgresql+psycopg")
    return url.render_as_string(hide_password=False)


def _validate_origin(origin: str) -> str:
    if "*" in origin:
        raise ValueError("wildcard origins are not allowed")
    parts = urlsplit(origin)
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise ValueError(f"invalid origin {origin!r}: expected scheme://host[:port]")
    if parts.path not in {"", "/"} or parts.query or parts.fragment or parts.username:
        raise ValueError(f"invalid origin {origin!r}: must not contain path, query or userinfo")
    return f"{parts.scheme}://{parts.netloc}"


def _validate_service_url(value: str, name: str) -> str:
    """HTTPS URL (plain HTTP only for loopback, e.g. the local Supabase CLI)."""
    parts = urlsplit(value.strip())
    if not parts.hostname:
        raise ValueError(f"{name} must be an absolute URL")
    if parts.scheme != "https" and not (
        parts.scheme == "http" and parts.hostname in _LOOPBACK_HOSTS
    ):
        raise ValueError(f"{name} must use https (http is allowed only for localhost)")
    if parts.query or parts.fragment or parts.username or parts.password:
        raise ValueError(f"{name} must not contain query, fragment or credentials")
    return value.strip().rstrip("/")


def _blank_to_none(value: object) -> object:
    return None if isinstance(value, str) and not value.strip() else value


class Settings(BaseSettings):
    """Runtime settings for the FastAPI process (fde_api_role only)."""

    model_config = SettingsConfigDict(
        env_file=ROOT_ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
        frozen=True,
        # Never echo raw input (e.g. a DATABASE_URL with its password) in errors.
        hide_input_in_errors=True,
    )

    app_env: AppEnv = Field(validation_alias="APP_ENV")
    database_url: SecretStr = Field(validation_alias="DATABASE_URL")
    cors_allowed_origins: Annotated[tuple[str, ...], NoDecode] = Field(
        validation_alias="CORS_ALLOWED_ORIGINS"
    )
    log_level: LogLevel = Field(default="INFO", validation_alias="LOG_LEVEL")
    db_connect_timeout_seconds: int = Field(
        default=3, ge=1, le=30, validation_alias="DB_CONNECT_TIMEOUT_SECONDS"
    )

    # Supabase Auth (ADR-0007). Tokens are verified locally against the JWKS.
    supabase_url: str = Field(validation_alias="SUPABASE_URL")
    supabase_jwks_url: str | None = Field(default=None, validation_alias="SUPABASE_JWKS_URL")
    supabase_jwt_issuer: str | None = Field(default=None, validation_alias="SUPABASE_JWT_ISSUER")
    supabase_jwt_audience: str = Field(
        default="authenticated", min_length=1, validation_alias="SUPABASE_JWT_AUDIENCE"
    )
    jwks_cache_ttl_seconds: int = Field(
        default=600, ge=30, le=86_400, validation_alias="JWKS_CACHE_TTL_SECONDS"
    )

    # In-process rate limiting (Milestone 12): requests per window, per caller.
    rate_limit_enabled: bool = Field(default=True, validation_alias="RATE_LIMIT_ENABLED")
    rate_limit_window_seconds: int = Field(
        default=60, ge=1, le=3600, validation_alias="RATE_LIMIT_WINDOW_SECONDS"
    )
    rate_limit_general: int = Field(
        default=300, ge=1, le=100_000, validation_alias="RATE_LIMIT_GENERAL"
    )
    rate_limit_write_heavy: int = Field(
        default=20, ge=1, le=100_000, validation_alias="RATE_LIMIT_WRITE_HEAVY"
    )
    rate_limit_deletion: int = Field(
        default=3, ge=1, le=1_000, validation_alias="RATE_LIMIT_DELETION"
    )

    @field_validator("database_url", mode="before")
    @classmethod
    def _validate_database_url(cls, value: object) -> str:
        if isinstance(value, SecretStr):
            value = value.get_secret_value()
        if not isinstance(value, str) or not value.strip():
            raise ValueError("DATABASE_URL is required")
        return normalize_database_url(value)

    @field_validator("supabase_url", mode="before")
    @classmethod
    def _validate_supabase_url(cls, value: object) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("SUPABASE_URL is required")
        return _validate_service_url(value, "SUPABASE_URL")

    @field_validator("supabase_jwks_url", mode="before")
    @classmethod
    def _validate_jwks_url(cls, value: object) -> str | None:
        value = _blank_to_none(value)
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("SUPABASE_JWKS_URL must be a URL")
        return _validate_service_url(value, "SUPABASE_JWKS_URL")

    @field_validator("supabase_jwt_issuer", mode="before")
    @classmethod
    def _validate_issuer(cls, value: object) -> object:
        return _blank_to_none(value)

    @field_validator("cors_allowed_origins", mode="before")
    @classmethod
    def _parse_cors_origins(cls, value: object) -> tuple[str, ...]:
        if isinstance(value, str):
            items = [item.strip() for item in value.split(",")]
        elif isinstance(value, list | tuple):
            items = [str(item).strip() for item in value]
        else:
            raise ValueError("CORS_ALLOWED_ORIGINS must be a comma-separated list of origins")
        origins = tuple(_validate_origin(item) for item in items if item)
        if not origins:
            raise ValueError("CORS_ALLOWED_ORIGINS must list at least one explicit origin")
        return origins

    @property
    def jwks_url(self) -> str:
        """Exact Supabase JWKS path unless explicitly overridden."""
        return self.supabase_jwks_url or f"{self.supabase_url}/auth/v1/.well-known/jwks.json"

    @property
    def jwt_issuer(self) -> str:
        return self.supabase_jwt_issuer or f"{self.supabase_url}/auth/v1"

    @property
    def sqlalchemy_url(self) -> URL:
        return make_url(self.database_url.get_secret_value())


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide settings, loaded once from the environment / root .env."""
    return Settings()  # values come from the environment
