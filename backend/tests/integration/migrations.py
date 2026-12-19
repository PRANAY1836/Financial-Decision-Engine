"""Run Alembic exactly like CI and local development: through infra/postgres/run-migrations.sh.

Revision 0004 creates a function as ``fde_integrity_validator``, which needs the
temporary ``fde_migrator`` membership that only the wrapper grants (and always
revokes). Needs ``bash`` and ``psql`` (PostgreSQL 16 client) on PATH. Alembic
runs with this interpreter (``FDE_ALEMBIC_PYTHON``), so no nested ``uv run``.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, text
from sqlalchemy.engine import make_url

from app.core.config import normalize_database_url

REPO_ROOT = Path(__file__).resolve().parents[3]
BACKEND_DIR = REPO_ROOT / "backend"
RUN_MIGRATIONS = REPO_ROOT / "infra" / "postgres" / "run-migrations.sh"


def head_revision() -> str:
    head = ScriptDirectory.from_config(Config(str(BACKEND_DIR / "alembic.ini"))).get_current_head()
    assert head is not None
    return head


def migration_env(db_env: dict[str, str]) -> dict[str, str]:
    admin = make_url(normalize_database_url(db_env["TEST_ADMIN_DATABASE_URL"]))
    assert admin.username
    assert admin.host
    assert admin.database
    assert admin.password
    env = dict(os.environ)
    env.update(
        POSTGRES_USER=admin.username,
        POSTGRES_DB=admin.database,
        PGUSER=admin.username,
        PGHOST=admin.host,
        PGPORT=str(admin.port or 5432),
        PGPASSWORD=str(admin.password),
        DIRECT_DATABASE_URL=db_env["DIRECT_DATABASE_URL"],
        FDE_ALEMBIC_PYTHON=sys.executable,
    )
    return env


def run_migrations(db_env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    bash = shutil.which("bash")
    if bash is None or shutil.which("psql") is None:
        pytest.fail("migrations need bash and psql (PostgreSQL 16 client) on PATH")
    return subprocess.run(  # noqa: S603  # fixed argv, no shell
        [bash, str(RUN_MIGRATIONS), *args],
        env=migration_env(db_env),
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )


def wrapper_log(result: subprocess.CompletedProcess[str]) -> list[str]:
    """Only the wrapper's own log lines (psql errors could quote SQL text)."""
    return [line for line in result.stderr.splitlines() if line.startswith("run-migrations:")]


def migrate(db_env: dict[str, str], *args: str) -> None:
    result = run_migrations(db_env, *args)
    assert result.returncode == 0, f"run-migrations.sh exited {result.returncode}: " + "\n".join(
        wrapper_log(result) + result.stderr.splitlines()[-15:]
    )


def current_versions(conn: Connection) -> list[str]:
    exists = conn.execute(text("SELECT to_regclass('app.alembic_version') IS NOT NULL")).scalar()
    if not exists:
        return []
    return list(conn.execute(text("SELECT version_num FROM app.alembic_version")).scalars())
