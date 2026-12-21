"""app.user_profiles: catalog shape, least-privilege grants and fail-closed RLS (ADR-0007).

Every behavioural check connects as the real runtime login role
(``fde_api_role``) and switches with ``SET LOCAL ROLE fde_rls_user`` exactly
like the API does. Each expected failure runs in its own transaction.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal

import pytest
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

pytestmark = pytest.mark.usefixtures("clean_profiles")

USER_A = str(uuid.uuid4())
USER_B = str(uuid.uuid4())
POLICY_EXPR = (
    "(user_id = (NULLIF(current_setting('app.current_user_id'::text, true), ''::text))::uuid)"
)
NON_RLS_ROLES = (
    "fde_api_role",
    "fde_deletion_worker",
    "fde_deletion_operator",
    # fde_deletion_executor: SELECT, DELETE since Milestone 11 (test_m11_schema_rls.py).
    "fde_integrity_validator",
    "anon",
    "authenticated",
    "public",
)
INSUFFICIENT_PRIVILEGE = "42501"


@contextmanager
def rls_tx(conn: Connection, user_id: str | None) -> Iterator[Connection]:
    """One transaction as fde_rls_user, optionally bound to ``user_id``."""
    conn.rollback()
    with conn.begin():
        conn.execute(text("SET LOCAL ROLE fde_rls_user"))
        if user_id is not None:
            conn.execute(
                text("SELECT set_config('app.current_user_id', :uid, true)"), {"uid": user_id}
            )
        yield conn


def sqlstate(exc: pytest.ExceptionInfo[DBAPIError]) -> str | None:
    return getattr(exc.value.orig, "sqlstate", None)


def seed(admin_conn: Connection, *user_ids: str) -> None:
    """Superuser seed (bypasses RLS) so there are rows that must stay invisible."""
    for user_id in user_ids:
        admin_conn.execute(
            text("INSERT INTO app.user_profiles (user_id) VALUES (:uid)"), {"uid": user_id}
        )
    admin_conn.commit()


def visible_ids(conn: Connection) -> list[str]:
    return [str(v) for v in conn.execute(text("SELECT user_id FROM app.user_profiles")).scalars()]


# --- Catalog -------------------------------------------------------------------


def test_table_shape_and_defaults(migrator_conn: Connection) -> None:
    rows = migrator_conn.execute(
        text(
            "SELECT column_name, data_type, character_maximum_length, numeric_precision, "
            "numeric_scale, is_nullable, column_default "
            "FROM information_schema.columns "
            "WHERE table_schema = 'app' AND table_name = 'user_profiles' "
            "ORDER BY ordinal_position"
        )
    ).all()
    assert [tuple(r) for r in rows] == [
        ("user_id", "uuid", None, None, None, "NO", None),
        ("display_name", "character varying", 120, None, None, "YES", None),
        (
            "timezone",
            "character varying",
            64,
            None,
            None,
            "NO",
            "'Asia/Kolkata'::character varying",
        ),
        ("currency_code", "character", 3, None, None, "NO", "'INR'::bpchar"),
        ("safety_buffer_inr", "numeric", None, 14, 2, "NO", "0.00"),
        ("default_horizon_days", "integer", None, 32, 0, "NO", "30"),
        (
            "default_income_certainty",
            "character varying",
            20,
            None,
            None,
            "NO",
            "'CONFIRMED_ONLY'::character varying",
        ),
        ("deletion_requested_at", "timestamp with time zone", None, None, None, "YES", None),
        ("created_at", "timestamp with time zone", None, None, None, "NO", "now()"),
        ("updated_at", "timestamp with time zone", None, None, None, "NO", "now()"),
    ]


def test_constraints_have_no_foreign_key_to_auth_users(migrator_conn: Connection) -> None:
    rows = migrator_conn.execute(
        text(
            "SELECT conname, contype, pg_get_constraintdef(oid) AS definition "
            "FROM pg_catalog.pg_constraint WHERE conrelid = 'app.user_profiles'::regclass "
            "ORDER BY conname"
        )
    ).all()
    constraints = {r.conname: (r.contype, r.definition) for r in rows}
    assert constraints == {
        "ck_user_profiles_currency_code_inr": ("c", "CHECK ((currency_code = 'INR'::bpchar))"),
        "ck_user_profiles_default_horizon_days_range": (
            "c",
            "CHECK (((default_horizon_days >= 1) AND (default_horizon_days <= 365)))",
        ),
        "ck_user_profiles_default_income_certainty": (
            "c",
            "CHECK (((default_income_certainty)::text = ANY ((ARRAY['CONFIRMED_ONLY'::character "
            "varying, 'INCLUDE_ESTIMATED'::character varying])::text[])))",
        ),
        "ck_user_profiles_safety_buffer_inr_non_negative": (
            "c",
            "CHECK ((safety_buffer_inr >= (0)::numeric))",
        ),
        "pk_user_profiles": ("p", "PRIMARY KEY (user_id)"),
    }
    assert all(contype != "f" for contype, _ in constraints.values())


def test_rls_is_enabled_and_forced_and_table_owned_by_migrator(migrator_conn: Connection) -> None:
    row = migrator_conn.execute(
        text(
            "SELECT relrowsecurity, relforcerowsecurity, pg_get_userbyid(relowner) AS owner "
            "FROM pg_catalog.pg_class WHERE oid = 'app.user_profiles'::regclass"
        )
    ).one()
    assert (row.relrowsecurity, row.relforcerowsecurity, row.owner) == (True, True, "fde_migrator")


def test_single_owner_isolation_policy_for_rls_user(migrator_conn: Connection) -> None:
    rows = migrator_conn.execute(
        text(
            "SELECT policyname, permissive, roles::text[] AS roles, cmd, qual, with_check "
            "FROM pg_catalog.pg_policies WHERE schemaname = 'app' AND tablename = 'user_profiles'"
            # The purge executor's policies (Milestone 11) are checked in test_m11_schema_rls.py.
            " AND policyname NOT LIKE '%\\_deletion\\_executor'"
        )
    ).all()
    assert [tuple(r) for r in rows] == [
        (
            "user_profiles_owner_isolation",
            "PERMISSIVE",
            ["fde_rls_user"],
            "ALL",
            POLICY_EXPR,
            POLICY_EXPR,
        )
    ]


def test_only_rls_user_has_table_privileges_and_no_delete(migrator_conn: Connection) -> None:
    rows = migrator_conn.execute(
        text(
            "SELECT CASE WHEN a.grantee = 0 THEN 'public' ELSE pg_get_userbyid(a.grantee) END "
            "AS grantee, a.privilege_type "
            "FROM pg_catalog.pg_class c, aclexplode(c.relacl) a "
            "WHERE c.oid = 'app.user_profiles'::regclass AND a.grantee <> c.relowner"
            " AND a.grantee <> 'fde_deletion_executor'::regrole"
        )
    ).all()
    assert sorted((r.grantee, r.privilege_type) for r in rows) == [
        ("fde_rls_user", "INSERT"),
        ("fde_rls_user", "SELECT"),
        ("fde_rls_user", "UPDATE"),
    ]


@pytest.mark.parametrize("role", NON_RLS_ROLES)
def test_other_roles_have_no_effective_table_privilege(
    migrator_conn: Connection, role: str
) -> None:
    privileges = migrator_conn.execute(
        text(
            "SELECT array_agg(p) FILTER (WHERE has_table_privilege(:role, "
            "'app.user_profiles', p)) FROM unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE',"
            "'TRUNCATE','REFERENCES','TRIGGER']) AS p"
        ),
        {"role": role},
    ).scalar_one()
    assert privileges is None


# --- fde_api_role without SET LOCAL ROLE --------------------------------------


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT * FROM app.user_profiles",
        "INSERT INTO app.user_profiles (user_id) VALUES (gen_random_uuid())",
        "UPDATE app.user_profiles SET display_name = 'x'",
        "DELETE FROM app.user_profiles",
    ],
)
def test_api_role_without_set_local_role_is_denied(api_conn: Connection, statement: str) -> None:
    api_conn.execute(text("SELECT set_config('app.current_user_id', :uid, true)"), {"uid": USER_A})
    with pytest.raises(DBAPIError) as excinfo:
        api_conn.execute(text(statement))
    assert sqlstate(excinfo) == INSUFFICIENT_PRIVILEGE
    api_conn.rollback()


# --- Fail-closed when app.current_user_id is unset, empty or garbage -----------


@pytest.mark.parametrize("bound", [None, ""], ids=["unset", "empty"])
def test_unbound_rls_user_sees_nothing_and_cannot_write(
    api_conn: Connection, admin_conn: Connection, bound: str | None
) -> None:
    seed(admin_conn, USER_A, USER_B)

    with rls_tx(api_conn, bound) as conn:
        assert conn.execute(text("SELECT current_user")).scalar_one() == "fde_rls_user"
        assert visible_ids(conn) == []
        updated = conn.execute(text("UPDATE app.user_profiles SET display_name = 'pwned'"))
        assert updated.rowcount == 0

    with pytest.raises(DBAPIError) as excinfo, rls_tx(api_conn, bound) as conn:
        conn.execute(
            text("INSERT INTO app.user_profiles (user_id) VALUES (:uid)"),
            {"uid": str(uuid.uuid4())},
        )
    assert sqlstate(excinfo) == INSUFFICIENT_PRIVILEGE  # new row violates RLS policy

    names = admin_conn.execute(text("SELECT display_name FROM app.user_profiles")).scalars()
    assert set(names) == {None}


def test_garbage_user_id_setting_fails_closed(api_conn: Connection, admin_conn: Connection) -> None:
    seed(admin_conn, USER_A)
    with pytest.raises(DBAPIError) as excinfo, rls_tx(api_conn, "not-a-uuid") as conn:
        visible_ids(conn)
    assert sqlstate(excinfo) == "22P02"  # invalid_text_representation


def test_rls_user_has_no_delete(api_conn: Connection, admin_conn: Connection) -> None:
    seed(admin_conn, USER_A)
    with pytest.raises(DBAPIError) as excinfo, rls_tx(api_conn, USER_A) as conn:
        conn.execute(text("DELETE FROM app.user_profiles"))
    assert sqlstate(excinfo) == INSUFFICIENT_PRIVILEGE


# --- Cross-user isolation --------------------------------------------------------


def test_user_a_reads_and_updates_only_own_row(
    api_conn: Connection, admin_conn: Connection
) -> None:
    with rls_tx(api_conn, USER_A) as conn:
        conn.execute(text("INSERT INTO app.user_profiles (user_id) VALUES (:uid)"), {"uid": USER_A})
    with rls_tx(api_conn, USER_B) as conn:
        conn.execute(text("INSERT INTO app.user_profiles (user_id) VALUES (:uid)"), {"uid": USER_B})

    with rls_tx(api_conn, USER_A) as conn:
        assert visible_ids(conn) == [USER_A]
        assert (
            conn.execute(
                text("SELECT count(*) FROM app.user_profiles WHERE user_id = :uid"),
                {"uid": USER_B},
            ).scalar_one()
            == 0
        )
        own = conn.execute(
            text("UPDATE app.user_profiles SET safety_buffer_inr = 1500.50"),
        )
        assert own.rowcount == 1
        other = conn.execute(
            text("UPDATE app.user_profiles SET display_name = 'pwned' WHERE user_id = :uid"),
            {"uid": USER_B},
        )
        assert other.rowcount == 0

    with pytest.raises(DBAPIError) as insert_exc, rls_tx(api_conn, USER_A) as conn:
        conn.execute(
            text("INSERT INTO app.user_profiles (user_id) VALUES (:uid) ON CONFLICT DO NOTHING"),
            {"uid": str(uuid.uuid4())},
        )
    assert sqlstate(insert_exc) == INSUFFICIENT_PRIVILEGE

    with pytest.raises(DBAPIError) as move_exc, rls_tx(api_conn, USER_A) as conn:
        conn.execute(
            text("UPDATE app.user_profiles SET user_id = :other"), {"other": str(uuid.uuid4())}
        )
    assert sqlstate(move_exc) == INSUFFICIENT_PRIVILEGE  # WITH CHECK rejects re-keying

    rows = admin_conn.execute(
        text("SELECT user_id::text, display_name, safety_buffer_inr FROM app.user_profiles")
    ).all()
    assert {r.user_id: (r.display_name, r.safety_buffer_inr) for r in rows} == {
        USER_A: (None, Decimal("1500.50")),
        USER_B: (None, Decimal("0.00")),
    }


def test_insert_for_another_user_is_rejected(api_conn: Connection) -> None:
    with pytest.raises(DBAPIError) as excinfo, rls_tx(api_conn, USER_A) as conn:
        conn.execute(text("INSERT INTO app.user_profiles (user_id) VALUES (:uid)"), {"uid": USER_B})
    assert sqlstate(excinfo) == INSUFFICIENT_PRIVILEGE


def test_rls_context_does_not_survive_the_transaction(api_conn: Connection) -> None:
    with rls_tx(api_conn, USER_A) as conn:
        assert conn.execute(text("SELECT current_user")).scalar_one() == "fde_rls_user"
    row = api_conn.execute(
        text("SELECT current_user, current_setting('app.current_user_id', true) AS uid")
    ).one()
    api_conn.rollback()
    assert row.current_user == "fde_api_role"
    assert row.uid in (None, "")


# --- Table owner is subject to FORCE ROW LEVEL SECURITY ------------------------


def test_owner_migrator_is_subject_to_forced_rls(
    migrator_conn: Connection, admin_conn: Connection
) -> None:
    seed(admin_conn, USER_A)
    migrator_conn.execute(
        text("SELECT set_config('app.current_user_id', :uid, true)"), {"uid": USER_A}
    )
    assert visible_ids(migrator_conn) == []  # no policy for fde_migrator: default deny
    updated = migrator_conn.execute(
        text("UPDATE app.user_profiles SET deletion_requested_at = now()")
    )
    assert updated.rowcount == 0
    migrator_conn.commit()
    flagged = admin_conn.execute(
        text("SELECT count(*) FROM app.user_profiles WHERE deletion_requested_at IS NOT NULL")
    ).scalar_one()
    assert flagged == 0
