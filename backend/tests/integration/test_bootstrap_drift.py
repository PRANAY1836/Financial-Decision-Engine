"""Drift convergence: re-running infra/postgres/init-roles.sh restores the frozen state.

Needs ``bash`` and ``psql`` (PostgreSQL 16 client) on PATH, plus the
connection URLs used by every integration test. The bootstrap superuser
(TEST_ADMIN_DATABASE_URL) drives the script exactly like a manual re-run.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import Connection, text
from sqlalchemy.engine import make_url

from app.core.config import normalize_database_url
from tests.integration.conftest import connect

REPO_ROOT = Path(__file__).resolve().parents[3]
INIT_ROLES_SCRIPT = REPO_ROOT / "infra" / "postgres" / "init-roles.sh"
NOINHERIT_LOGIN_ROLES = ("fde_api_role", "fde_deletion_worker", "fde_deletion_operator")
PASSWORD_SOURCES = {
    "FDE_MIGRATOR_PASSWORD": "DIRECT_DATABASE_URL",
    "FDE_API_ROLE_PASSWORD": "DATABASE_URL",
    "FDE_DELETION_WORKER_PASSWORD": "WORKER_DATABASE_URL",
    "FDE_DELETION_OPERATOR_PASSWORD": "OPERATOR_DATABASE_URL",
}


def _password(url: str) -> str:
    password = make_url(normalize_database_url(url)).password
    assert password, "connection URL has no password"
    return str(password)


def _bootstrap_env(db_env: dict[str, str]) -> dict[str, str]:
    admin = make_url(normalize_database_url(db_env["TEST_ADMIN_DATABASE_URL"]))
    assert admin.username
    assert admin.host
    assert admin.database
    env = {k: v for k, v in os.environ.items() if not k.endswith("_PASSWORD_FILE")}
    env.update(
        POSTGRES_USER=admin.username,
        POSTGRES_DB=admin.database,
        PGUSER=admin.username,
        PGHOST=admin.host,
        PGPORT=str(admin.port or 5432),
        PGPASSWORD=_password(db_env["TEST_ADMIN_DATABASE_URL"]),
    )
    for var, url_var in PASSWORD_SOURCES.items():
        env[var] = _password(db_env[url_var])
    return env


def _run_init_roles(env: dict[str, str]) -> None:
    bash = shutil.which("bash")
    if bash is None or shutil.which("psql") is None:
        pytest.fail("drift test needs bash and psql (PostgreSQL 16 client) on PATH")
    result = subprocess.run(  # noqa: S603  # fixed argv, no shell
        [bash, str(INIT_ROLES_SCRIPT)],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    # Only the script's own log lines: psql errors could quote SQL text.
    log = [line for line in result.stderr.splitlines() if line.startswith("init-roles:")]
    assert result.returncode == 0, f"init-roles.sh exited {result.returncode}: {log}"


def _inherit_state(conn: Connection) -> dict[str, bool]:
    return {
        r.rolname: r.rolinherit
        for r in conn.execute(
            text("SELECT rolname, rolinherit FROM pg_catalog.pg_roles WHERE rolname = ANY(:roles)"),
            {"roles": list(NOINHERIT_LOGIN_ROLES)},
        )
    }


def _membership_options(conn: Connection) -> list[tuple[bool, bool]]:
    return [
        (r.inherit_option, r.set_option)
        for r in conn.execute(
            text(
                "SELECT am.inherit_option, am.set_option FROM pg_catalog.pg_auth_members am "
                "WHERE am.roleid = 'fde_rls_user'::regrole "
                "AND am.member = 'fde_api_role'::regrole"
            )
        )
    ]


@pytest.fixture
def bootstrap_env(db_env: dict[str, str]) -> Iterator[dict[str, str]]:
    env = _bootstrap_env(db_env)
    yield env
    # Whatever happened in the test, leave the database in the frozen state.
    _run_init_roles(env)


def test_rerun_converges_inherit_drift_to_noinherit(
    db_env: dict[str, str], bootstrap_env: dict[str, str]
) -> None:
    for admin in connect(db_env["TEST_ADMIN_DATABASE_URL"]):
        # Simulate drift on every attribute this cleanup protects.
        for role in NOINHERIT_LOGIN_ROLES:
            admin.execute(text(f'ALTER ROLE "{role}" INHERIT'))
        admin.execute(text("GRANT fde_rls_user TO fde_api_role WITH INHERIT TRUE"))
        admin.commit()
        assert _inherit_state(admin) == dict.fromkeys(NOINHERIT_LOGIN_ROLES, True)
        assert _membership_options(admin) == [(True, True)]
        admin.rollback()

        _run_init_roles(bootstrap_env)

        assert _inherit_state(admin) == dict.fromkeys(NOINHERIT_LOGIN_ROLES, False)
        assert _membership_options(admin) == [(False, True)]
