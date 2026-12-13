from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.config import Settings, normalize_database_url
from tests.conftest import make_settings

REQUIRED = ("APP_ENV", "DATABASE_URL", "CORS_ALLOWED_ORIGINS", "SUPABASE_URL")


def _clear_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        *REQUIRED,
        "LOG_LEVEL",
        "SUPABASE_JWKS_URL",
        "SUPABASE_JWT_ISSUER",
        "SUPABASE_JWT_AUDIENCE",
        "JWKS_CACHE_TTL_SECONDS",
    ):
        monkeypatch.delenv(name, raising=False)


def test_loads_valid_settings_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_env(monkeypatch)
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("DATABASE_URL", "postgresql://fde_api_role:pw@localhost:5432/fde")
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "http://localhost:5173, https://app.example.com")
    monkeypatch.setenv("SUPABASE_URL", "https://abcd1234.supabase.co/")

    settings = Settings(_env_file=None)

    assert settings.app_env == "local"
    assert settings.cors_allowed_origins == ("http://localhost:5173", "https://app.example.com")
    assert settings.sqlalchemy_url.drivername == "postgresql+psycopg"
    assert settings.sqlalchemy_url.username == "fde_api_role"
    assert settings.jwks_url == "https://abcd1234.supabase.co/auth/v1/.well-known/jwks.json"
    assert settings.jwt_issuer == "https://abcd1234.supabase.co/auth/v1"
    assert settings.supabase_jwt_audience == "authenticated"
    assert settings.jwks_cache_ttl_seconds == 600


@pytest.mark.parametrize("missing", REQUIRED)
def test_rejects_missing_required_variable(monkeypatch: pytest.MonkeyPatch, missing: str) -> None:
    _clear_env(monkeypatch)
    values = {
        "APP_ENV": "local",
        "DATABASE_URL": "postgresql://u:p@localhost/fde",
        "CORS_ALLOWED_ORIGINS": "http://localhost:5173",
        "SUPABASE_URL": "https://abcd1234.supabase.co",
    }
    for name, value in values.items():
        if name != missing:
            monkeypatch.setenv(name, value)

    with pytest.raises(ValidationError) as excinfo:
        Settings(_env_file=None)
    assert missing in str(excinfo.value)


@pytest.mark.parametrize("value", ["", "   ", "  ,  "])
def test_rejects_empty_values(value: str) -> None:
    with pytest.raises(ValidationError):
        make_settings(CORS_ALLOWED_ORIGINS=value)
    with pytest.raises(ValidationError):
        make_settings(DATABASE_URL=value)


@pytest.mark.parametrize(
    "origins",
    [
        "*",
        "http://localhost:5173,*",
        "https://*.example.com",
        "*://example.com",
    ],
)
def test_rejects_wildcard_cors_origins(origins: str) -> None:
    with pytest.raises(ValidationError, match="wildcard"):
        make_settings(CORS_ALLOWED_ORIGINS=origins)


@pytest.mark.parametrize(
    "origin",
    ["localhost:5173", "ftp://example.com", "https://example.com/path", "https://u:p@example.com"],
)
def test_rejects_malformed_cors_origins(origin: str) -> None:
    with pytest.raises(ValidationError):
        make_settings(CORS_ALLOWED_ORIGINS=origin)


def test_rejects_unknown_app_env() -> None:
    with pytest.raises(ValidationError):
        make_settings(APP_ENV="prod")


@pytest.mark.parametrize(
    "url",
    [
        "sqlite:///./fde.db",
        "sqlite+pysqlite:///:memory:",
        "mysql://u:p@localhost/fde",
        "not a url",
        "postgresql://localhost/fde",  # no user
    ],
)
def test_rejects_non_postgres_database_urls(url: str) -> None:
    with pytest.raises(ValidationError):
        make_settings(DATABASE_URL=url)


@pytest.mark.parametrize(
    "url",
    [
        "postgres://u:p@h:5432/db",
        "postgresql://u:p@h:5432/db",
        "postgresql+psycopg://u:p@h:5432/db",
    ],
)
def test_normalizes_postgres_urls_to_psycopg(url: str) -> None:
    assert normalize_database_url(url) == "postgresql+psycopg://u:p@h:5432/db"


def test_database_url_is_not_exposed_in_repr() -> None:
    settings = make_settings(DATABASE_URL="postgresql://u:supersecret@h/db")
    assert "supersecret" not in repr(settings)
    assert "supersecret" not in str(settings.model_dump())


def test_validation_errors_do_not_echo_database_password() -> None:
    with pytest.raises(ValidationError) as excinfo:
        make_settings(DATABASE_URL="mysql://u:topsecretpw@h/db")
    assert "topsecretpw" not in str(excinfo.value)


def test_auth_overrides_are_respected() -> None:
    settings = make_settings(
        SUPABASE_JWKS_URL="https://keys.example.com/jwks.json",
        SUPABASE_JWT_ISSUER="https://issuer.example.com/auth/v1",
        SUPABASE_JWT_AUDIENCE="authenticated",
        JWKS_CACHE_TTL_SECONDS=120,
    )
    assert settings.jwks_url == "https://keys.example.com/jwks.json"
    assert settings.jwt_issuer == "https://issuer.example.com/auth/v1"
    assert settings.jwks_cache_ttl_seconds == 120


@pytest.mark.parametrize(
    "url",
    [
        "http://abcd1234.supabase.co",  # plain http to a non-loopback host
        "ftp://abcd1234.supabase.co",
        "https://user:pw@abcd1234.supabase.co",
        "https://abcd1234.supabase.co?x=1",
        "not a url",
        "",
    ],
)
def test_rejects_unsafe_supabase_urls(url: str) -> None:
    with pytest.raises(ValidationError):
        make_settings(SUPABASE_URL=url)
    if url:
        with pytest.raises(ValidationError):
            make_settings(SUPABASE_JWKS_URL=url)


def test_allows_http_for_local_supabase_cli() -> None:
    settings = make_settings(SUPABASE_URL="http://127.0.0.1:54321")
    assert settings.jwks_url == "http://127.0.0.1:54321/auth/v1/.well-known/jwks.json"
