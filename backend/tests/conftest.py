"""Shared pytest fixtures.

Unit tests build Settings explicitly and never read the developer's .env.
Integration tests (marker ``integration``) need a real PostgreSQL 16 that was
bootstrapped by infra/postgres/init-roles.sh; connection URLs come from the
environment or the repository-root .env file.
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest
from dotenv import dotenv_values
from fastapi.testclient import TestClient

from app.core.config import ROOT_ENV_FILE, Settings
from app.main import create_app

INTEGRATION_ENV_VARS = (
    "DATABASE_URL",
    "DIRECT_DATABASE_URL",
    "WORKER_DATABASE_URL",
    "OPERATOR_DATABASE_URL",
    "TEST_ADMIN_DATABASE_URL",
)

# Nothing in the test session may pick up the developer's .env implicitly.
UNREACHABLE_DATABASE_URL = (
    "postgresql+psycopg://fde_api_role:not-a-real-password@127.0.0.1:1/fde"  # port 1: closed
)
# Never resolved: tests inject a JWKS fetcher (or run a loopback JWKS server).
TEST_SUPABASE_URL = "https://fde-test.supabase.invalid"


def make_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "APP_ENV": "test",
        "DATABASE_URL": UNREACHABLE_DATABASE_URL,
        "CORS_ALLOWED_ORIGINS": "http://localhost:5173",
        "DB_CONNECT_TIMEOUT_SECONDS": 2,
        "SUPABASE_URL": TEST_SUPABASE_URL,
        # Existing suites make hundreds of calls per app; the M12 tests switch it on.
        "RATE_LIMIT_ENABLED": False,
    }
    values.update(overrides)
    return Settings.model_validate(values)


def integration_env() -> dict[str, str]:
    """Process environment first, then the root .env file."""
    file_values = {k: v for k, v in dotenv_values(ROOT_ENV_FILE).items() if v is not None}
    resolved: dict[str, str] = {}
    for name in INTEGRATION_ENV_VARS:
        value = os.environ.get(name) or file_values.get(name)
        if value:
            resolved[name] = value
    return resolved


@pytest.fixture(scope="session")
def db_env() -> dict[str, str]:
    env = integration_env()
    missing = [name for name in INTEGRATION_ENV_VARS if name not in env]
    if missing:
        pytest.fail(
            "integration tests need a bootstrapped PostgreSQL 16 and these variables "
            f"(environment or root .env): {', '.join(missing)}. "
            "Run unit tests only with: uv run pytest -m 'not integration'"
        )
    return env


@pytest.fixture
def unit_client() -> Iterator[TestClient]:
    """App wired to an unreachable database; for tests that never touch the DB."""
    with TestClient(create_app(make_settings()), raise_server_exceptions=False) as client:
        yield client
