"""Acceptance criterion 2: LOGIN roles authenticate, NOLOGIN roles cannot."""

from __future__ import annotations

import pytest
from sqlalchemy import Connection, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError

from app.core.config import normalize_database_url
from tests.integration.conftest import connect

LOGIN_ROLES = {
    "DIRECT_DATABASE_URL": "fde_migrator",
    "DATABASE_URL": "fde_api_role",
    "WORKER_DATABASE_URL": "fde_deletion_worker",
    "OPERATOR_DATABASE_URL": "fde_deletion_operator",
}
NOLOGIN_ROLES = (
    "fde_rls_user",
    "fde_deletion_executor",
    "fde_integrity_validator",
    "anon",
    "authenticated",
)


@pytest.mark.parametrize(("env_var", "expected_role"), sorted(LOGIN_ROLES.items()))
def test_login_role_authenticates_with_its_url(
    db_env: dict[str, str], env_var: str, expected_role: str
) -> None:
    for conn in connect(db_env[env_var]):
        current_user, session_user = conn.execute(
            text("SELECT current_user::text, session_user::text")
        ).one()
        assert current_user == expected_role
        assert session_user == expected_role


def test_each_login_role_has_its_own_password(db_env: dict[str, str]) -> None:
    passwords = [make_url(normalize_database_url(db_env[v])).password for v in LOGIN_ROLES]
    assert all(passwords)
    assert len(set(passwords)) == len(passwords)


@pytest.mark.parametrize("role", NOLOGIN_ROLES)
def test_nologin_role_cannot_log_in_and_has_no_password(
    admin_conn: Connection, db_env: dict[str, str], role: str
) -> None:
    canlogin, has_password = admin_conn.execute(
        text(
            "SELECT rolcanlogin, rolpassword IS NOT NULL FROM pg_catalog.pg_authid "
            "WHERE rolname = :role"
        ),
        {"role": role},
    ).one()
    assert canlogin is False
    assert has_password is False

    # Try to log in as the role, reusing a real password: the server must refuse.
    api_url = make_url(normalize_database_url(db_env["DATABASE_URL"]))
    attempt = api_url.set(username=role).render_as_string(hide_password=False)
    with pytest.raises(OperationalError):
        for _ in connect(attempt):
            pass
