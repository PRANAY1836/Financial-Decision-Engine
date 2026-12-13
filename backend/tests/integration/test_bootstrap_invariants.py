"""Bootstrap invariants from infra/postgres/init-roles.sh (ADR-0007)."""

from __future__ import annotations

import pytest
from sqlalchemy import Connection, text

from tests.integration.conftest import connect

ALL_ROLES = (
    "fde_migrator",
    "fde_api_role",
    "fde_deletion_worker",
    "fde_deletion_operator",
    "fde_rls_user",
    "fde_deletion_executor",
    "fde_integrity_validator",
)
USAGE_GRANTED = (
    "fde_rls_user",
    "fde_deletion_worker",
    "fde_deletion_operator",
    "fde_deletion_executor",
    "fde_integrity_validator",
)
# fde_api_role: membership in fde_rls_user is INHERIT FALSE, so no implicit USAGE.
USAGE_DENIED = ("fde_api_role", "public", "anon", "authenticated")
CREATE_DENIED = (
    "fde_api_role",
    "fde_rls_user",
    "fde_deletion_worker",
    "fde_deletion_operator",
    "fde_deletion_executor",
    "fde_integrity_validator",
    "public",
    "anon",
    "authenticated",
)


def _has_schema_privilege(conn: Connection, role: str, privilege: str) -> bool:
    result = conn.execute(
        text("SELECT pg_catalog.has_schema_privilege(:role, 'app', :priv)"),
        {"role": role, "priv": privilege},
    ).scalar_one()
    assert isinstance(result, bool)
    return result


def test_server_is_postgresql_16(migrator_conn: Connection) -> None:
    version_num = int(migrator_conn.execute(text("SHOW server_version_num")).scalar_one())
    assert 160000 <= version_num < 170000


def test_app_schema_owned_by_migrator(migrator_conn: Connection) -> None:
    owner = migrator_conn.execute(
        text("SELECT pg_catalog.pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname = 'app'")
    ).scalar_one()
    assert owner == "fde_migrator"


def test_public_schema_has_no_relations(migrator_conn: Connection) -> None:
    relations = migrator_conn.execute(
        text(
            "SELECT c.relname FROM pg_catalog.pg_class c "
            "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relkind IN ('r','p','v','m','f','S')"
        )
    ).all()
    assert relations == []


@pytest.mark.parametrize("role", USAGE_GRANTED)
def test_usage_granted(migrator_conn: Connection, role: str) -> None:
    assert _has_schema_privilege(migrator_conn, role, "USAGE") is True


@pytest.mark.parametrize("role", USAGE_DENIED)
def test_usage_denied(migrator_conn: Connection, role: str) -> None:
    assert _has_schema_privilege(migrator_conn, role, "USAGE") is False


@pytest.mark.parametrize("role", CREATE_DENIED)
def test_create_denied(migrator_conn: Connection, role: str) -> None:
    assert _has_schema_privilege(migrator_conn, role, "CREATE") is False


def test_no_role_is_superuser_or_bypasses_rls(migrator_conn: Connection) -> None:
    rows = migrator_conn.execute(
        text(
            "SELECT rolname, rolsuper, rolbypassrls FROM pg_catalog.pg_roles "
            "WHERE rolname = ANY(:roles) ORDER BY rolname"
        ),
        {"roles": list(ALL_ROLES)},
    ).all()
    assert sorted(r.rolname for r in rows) == sorted(ALL_ROLES)
    offenders = [r.rolname for r in rows if r.rolsuper or r.rolbypassrls]
    assert offenders == []


def test_login_attributes_match_role_model(migrator_conn: Connection) -> None:
    rows: dict[str, bool] = dict(
        migrator_conn.execute(
            text(
                "SELECT rolname, rolcanlogin FROM pg_catalog.pg_roles WHERE rolname = ANY(:roles)"
            ),
            {"roles": [*ALL_ROLES, "anon", "authenticated"]},
        ).all()
    )
    assert rows == {
        "fde_migrator": True,
        "fde_api_role": True,
        "fde_deletion_worker": True,
        "fde_deletion_operator": True,
        "fde_rls_user": False,
        "fde_deletion_executor": False,
        "fde_integrity_validator": False,
        "anon": False,
        "authenticated": False,
    }


NOINHERIT_LOGIN_ROLES = ("fde_api_role", "fde_deletion_worker", "fde_deletion_operator")


def test_runtime_login_roles_are_noinherit(migrator_conn: Connection) -> None:
    rows: dict[str, bool] = {
        r.rolname: r.rolinherit
        for r in migrator_conn.execute(
            text("SELECT rolname, rolinherit FROM pg_catalog.pg_roles WHERE rolname = ANY(:roles)"),
            {"roles": list(NOINHERIT_LOGIN_ROLES)},
        )
    }
    assert rows == dict.fromkeys(NOINHERIT_LOGIN_ROLES, False)


def test_migrator_has_no_lingering_temporary_memberships(migrator_conn: Connection) -> None:
    memberships = migrator_conn.execute(
        text(
            "SELECT r.rolname FROM pg_catalog.pg_auth_members m "
            "JOIN pg_catalog.pg_roles r ON r.oid = m.roleid "
            "JOIN pg_catalog.pg_roles u ON u.oid = m.member "
            "WHERE u.rolname = 'fde_migrator' "
            "AND r.rolname IN ('fde_integrity_validator', 'fde_deletion_executor')"
        )
    ).all()
    assert memberships == []


def test_api_role_membership_in_rls_user_is_set_only(migrator_conn: Connection) -> None:
    row = migrator_conn.execute(
        text(
            "SELECT am.inherit_option, am.set_option FROM pg_catalog.pg_auth_members am "
            "JOIN pg_catalog.pg_roles g ON g.oid = am.roleid "
            "JOIN pg_catalog.pg_roles m ON m.oid = am.member "
            "WHERE g.rolname = 'fde_rls_user' AND m.rolname = 'fde_api_role'"
        )
    ).all()
    assert [(r.inherit_option, r.set_option) for r in row] == [(False, True)]
    member, usage, can_set = migrator_conn.execute(
        text(
            "SELECT pg_catalog.pg_has_role('fde_api_role', 'fde_rls_user', 'MEMBER'), "
            "pg_catalog.pg_has_role('fde_api_role', 'fde_rls_user', 'USAGE'), "
            "pg_catalog.pg_has_role('fde_api_role', 'fde_rls_user', 'SET')"
        )
    ).one()
    assert (member, usage, can_set) == (True, False, True)


def test_api_role_does_not_inherit_rls_user_without_set_local_role(
    db_env: dict[str, str],
) -> None:
    """fde_api_role gets fde_rls_user's privileges only after SET LOCAL ROLE."""
    for conn in connect(db_env["DATABASE_URL"]):
        before = conn.execute(
            text(
                "SELECT current_user::text, "
                "pg_catalog.has_schema_privilege(current_user, 'app', 'USAGE')"
            )
        ).one()
        assert tuple(before) == ("fde_api_role", False)
        conn.rollback()  # end the autobegun transaction before an explicit one

        with conn.begin():
            conn.execute(text("SET LOCAL ROLE fde_rls_user"))
            during = conn.execute(
                text(
                    "SELECT current_user::text, session_user::text, "
                    "pg_catalog.has_schema_privilege(current_user, 'app', 'USAGE')"
                )
            ).one()
            assert tuple(during) == ("fde_rls_user", "fde_api_role", True)

        # SET LOCAL ends with the transaction: back to the non-inheriting login role.
        after = conn.execute(
            text(
                "SELECT current_user::text, "
                "pg_catalog.has_schema_privilege(current_user, 'app', 'USAGE')"
            )
        ).one()
        assert tuple(after) == ("fde_api_role", False)


@pytest.mark.parametrize("role", ["fde_deletion_worker", "fde_deletion_operator"])
def test_deletion_login_roles_have_no_direct_table_privileges(
    migrator_conn: Connection, role: str
) -> None:
    grants = migrator_conn.execute(
        text(
            "SELECT table_schema, table_name, privilege_type "
            "FROM information_schema.role_table_grants WHERE grantee = :role"
        ),
        {"role": role},
    ).all()
    assert grants == []
