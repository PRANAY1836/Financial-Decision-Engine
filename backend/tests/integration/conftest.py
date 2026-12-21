from __future__ import annotations

from collections.abc import Iterator

import pytest
from sqlalchemy import Connection, create_engine, text
from sqlalchemy.pool import NullPool

from app.core.config import normalize_database_url
from tests.integration.migrations import current_versions, head_revision, migrate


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


@pytest.fixture
def migrated(db_env: dict[str, str]) -> None:
    """Database at Alembic head; cheap no-op when it already is.

    Migrations run through infra/postgres/run-migrations.sh (revision 0004
    needs its temporary fde_integrity_validator membership).
    """
    for admin in connect(db_env["TEST_ADMIN_DATABASE_URL"]):
        at_head = current_versions(admin) == [head_revision()]
        admin.rollback()
    if not at_head:
        migrate(db_env, "upgrade", "head")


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
            # Deletion requests have no FK to profiles (they outlive the purge).
            if admin.execute(text("SELECT to_regclass('app.account_deletion_requests')")).scalar():
                admin.execute(text("TRUNCATE app.account_deletion_requests"))
            admin.commit()

    truncate()
    yield
    truncate()
