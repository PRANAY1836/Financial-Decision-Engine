from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, create_engine, text
from sqlalchemy.pool import NullPool

from app.core.config import normalize_database_url


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Mark every test under tests/integration as ``integration``."""
    for item in items:
        if "tests/integration" in item.nodeid.replace("\\", "/"):
            item.add_marker(pytest.mark.integration)


def connect(url: str) -> Iterator[Connection]:
    engine = create_engine(
        normalize_database_url(url), poolclass=NullPool, connect_args={"connect_timeout": 5}
    )
    try:
        with engine.connect() as conn:
            yield conn
    finally:
        engine.dispose()


@pytest.fixture
def admin_conn(db_env: dict[str, str]) -> Iterator[Connection]:
    """Bootstrap superuser: catalog checks that need pg_authid only."""
    yield from connect(db_env["TEST_ADMIN_DATABASE_URL"])


@pytest.fixture
def migrator_conn(db_env: dict[str, str]) -> Iterator[Connection]:
    yield from connect(db_env["DIRECT_DATABASE_URL"])


BACKEND_DIR = Path(__file__).resolve().parents[2]


def alembic_config_for(direct_url: str) -> Config:
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.attributes["configure_logger"] = False  # keep pytest's logging intact
    os.environ["DIRECT_DATABASE_URL"] = direct_url
    return config


@pytest.fixture
def migrated(db_env: dict[str, str]) -> None:
    """Database at Alembic head (as fde_migrator); cheap no-op when already there."""
    previous = os.environ.get("DIRECT_DATABASE_URL")
    try:
        command.upgrade(alembic_config_for(db_env["DIRECT_DATABASE_URL"]), "head")
    finally:
        if previous is None:
            os.environ.pop("DIRECT_DATABASE_URL", None)
        else:
            os.environ["DIRECT_DATABASE_URL"] = previous


@pytest.fixture
def api_conn(db_env: dict[str, str]) -> Iterator[Connection]:
    """Runtime login role (fde_api_role) on its own unpooled connection."""
    yield from connect(db_env["DATABASE_URL"])


@pytest.fixture
def clean_profiles(db_env: dict[str, str], migrated: None) -> Iterator[None]:
    """Empty app.user_profiles before and after the test.

    Uses the test-only bootstrap superuser: no application role has DELETE on
    the table, and FORCE ROW LEVEL SECURITY hides every row from the owner.
    """

    def truncate() -> None:
        for admin in connect(db_env["TEST_ADMIN_DATABASE_URL"]):
            admin.execute(text("TRUNCATE app.user_profiles CASCADE"))
            admin.commit()

    truncate()
    yield
    truncate()
