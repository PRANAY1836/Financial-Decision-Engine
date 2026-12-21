"""Milestone 3 tables in PostgreSQL 16: catalog, privileges, RLS, composite FKs, trigger.

Behavioural checks connect as the runtime login role (``fde_api_role``) and
switch with ``SET LOCAL ROLE fde_rls_user`` exactly like the API does.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from tests.integration.helpers import (
    CHECK_VIOLATION,
    FOREIGN_KEY_VIOLATION,
    INSERT_SNAPSHOT,
    INSUFFICIENT_PRIVILEGE,
    SNAPSHOT_BOUNDARY_IN_FUTURE,
    admin_seed_account,
    rls_tx,
    snapshot_values,
    sqlstate,
)

pytestmark = pytest.mark.usefixtures("clean_profiles")

M3_TABLES = ("accounts", "categories", "balance_snapshots")
EXPECTED_RLS_PRIVILEGES = {
    "accounts": {"SELECT", "INSERT", "UPDATE"},
    "categories": {"SELECT", "INSERT", "UPDATE"},
    "balance_snapshots": {"SELECT", "INSERT"},
}
POLICY_EXPR = (
    "(user_id = (NULLIF(current_setting('app.current_user_id'::text, true), ''::text))::uuid)"
)
OTHER_ROLES = (
    "fde_api_role",
    "fde_deletion_worker",
    "fde_deletion_operator",
    # fde_deletion_executor: SELECT, DELETE since Milestone 11 (test_m11_schema_rls.py).
    "fde_integrity_validator",
    "anon",
    "authenticated",
    "public",
)
ALL_PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER")


# --- catalog ---------------------------------------------------------------------------------


def test_tables_live_in_app_owned_by_migrator_with_forced_rls(admin_conn: Connection) -> None:
    rows = admin_conn.execute(
        text(
            "SELECT c.relname, pg_get_userbyid(c.relowner) AS owner, "
            "c.relrowsecurity, c.relforcerowsecurity "
            "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'app' AND c.relkind = 'r' AND c.relname = ANY(:t)"
        ),
        {"t": list(M3_TABLES)},
    ).all()
    assert {
        r.relname: (r.owner, r.relrowsecurity, r.relforcerowsecurity) for r in rows
    } == dict.fromkeys(M3_TABLES, ("fde_migrator", True, True))
    public = admin_conn.execute(
        text(
            "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public'"
        )
    ).scalar_one()
    assert public == 0


def test_each_table_has_one_fail_closed_policy_for_rls_user(admin_conn: Connection) -> None:
    rows = admin_conn.execute(
        text(
            "SELECT tablename, policyname, permissive, roles::text[] AS roles, cmd, qual, "
            "with_check FROM pg_policies WHERE schemaname = 'app' AND tablename = ANY(:t)"
            # The purge executor's policies (Milestone 11) are checked in test_m11_schema_rls.py.
            " AND policyname NOT LIKE '%\\_deletion\\_executor'"
        ),
        {"t": list(M3_TABLES)},
    ).all()
    assert sorted(r.tablename for r in rows) == sorted(M3_TABLES)
    for r in rows:
        assert r.policyname == f"{r.tablename}_owner_isolation"
        assert (r.permissive, r.roles, r.cmd) == ("PERMISSIVE", ["fde_rls_user"], "ALL")
        assert r.qual == POLICY_EXPR
        assert r.with_check == POLICY_EXPR


def test_rls_user_privileges_are_least_privilege(admin_conn: Connection) -> None:
    for table, expected in EXPECTED_RLS_PRIVILEGES.items():
        granted = {
            privilege
            for privilege in ALL_PRIVILEGES
            if admin_conn.execute(
                text("SELECT has_table_privilege('fde_rls_user', :t, :p)"),
                {"t": f"app.{table}", "p": privilege},
            ).scalar_one()
        }
        assert granted == expected, table
    # Immutable snapshot history: no UPDATE, and nothing can be deleted anywhere.
    assert "UPDATE" not in EXPECTED_RLS_PRIVILEGES["balance_snapshots"]
    assert all("DELETE" not in privileges for privileges in EXPECTED_RLS_PRIVILEGES.values())


@pytest.mark.parametrize("role", OTHER_ROLES)
def test_other_roles_have_no_table_privileges(admin_conn: Connection, role: str) -> None:
    for table in M3_TABLES:
        acl = admin_conn.execute(
            text(
                "SELECT coalesce(array_agg(a.privilege_type), '{}') FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace, "
                "aclexplode(coalesce(c.relacl, acldefault('r', c.relowner))) a "
                "WHERE n.nspname = 'app' AND c.relname = :t AND a.grantee = "
                "CASE WHEN :r = 'public' THEN 0 ELSE (SELECT oid FROM pg_roles WHERE rolname = :r) "
                "END"
            ),
            {"t": table, "r": role},
        ).scalar_one()
        assert acl == [], (role, table)


def _constraints(admin_conn: Connection, table: str) -> dict[str, tuple[str, str]]:
    rows = admin_conn.execute(
        text(
            "SELECT conname, contype, pg_get_constraintdef(oid) AS definition FROM pg_constraint "
            "WHERE conrelid = CAST(:t AS regclass)"
        ),
        {"t": f"app.{table}"},
    ).all()
    return {r.conname: (r.contype, r.definition) for r in rows}


def test_tenant_safe_keys_and_composite_foreign_keys(admin_conn: Connection) -> None:
    accounts = _constraints(admin_conn, "accounts")
    categories = _constraints(admin_conn, "categories")
    snapshots = _constraints(admin_conn, "balance_snapshots")

    assert accounts["uq_accounts_user_id_id"] == ("u", "UNIQUE (user_id, id)")
    assert accounts["fk_accounts_user_id_user_profiles"] == (
        "f",
        "FOREIGN KEY (user_id) REFERENCES app.user_profiles(user_id)",
    )
    assert categories["uq_categories_user_id_id"] == ("u", "UNIQUE (user_id, id)")
    assert categories["fk_categories_user_id_user_profiles"] == (
        "f",
        "FOREIGN KEY (user_id) REFERENCES app.user_profiles(user_id)",
    )
    assert snapshots["uq_balance_snapshots_user_id_id"] == ("u", "UNIQUE (user_id, id)")
    assert snapshots["uq_balance_snapshots_user_id_account_id_id"] == (
        "u",
        "UNIQUE (user_id, account_id, id)",
    )
    assert snapshots["fk_balance_snapshots_user_id_account_id_accounts"] == (
        "f",
        "FOREIGN KEY (user_id, account_id) REFERENCES app.accounts(user_id, id)",
    )
    # No single-column FK from snapshots to accounts.id (it would not be tenant-safe).
    assert [name for name, (kind, _) in snapshots.items() if kind == "f"] == [
        "fk_balance_snapshots_user_id_account_id_accounts"
    ]
    # And no FK to Supabase's auth schema anywhere.
    for constraints in (accounts, categories, snapshots):
        assert not any("auth." in definition for _, definition in constraints.values())


def test_check_constraints(admin_conn: Connection) -> None:
    accounts = _constraints(admin_conn, "accounts")
    snapshots = _constraints(admin_conn, "balance_snapshots")
    categories = _constraints(admin_conn, "categories")
    assert "BANK_SAVINGS" in accounts["ck_accounts_account_type"][1]
    assert "'INR'" in accounts["ck_accounts_currency_code_inr"][1]
    assert "EXPENSE" in categories["ck_categories_kind"][1]
    coupling = snapshots["ck_balance_snapshots_boundary_mode_cutoff_rank"][1]
    for fragment in (
        "'START_OF_DAY'",
        "cutoff_rank = 1",
        "'AS_OF_TIMESTAMP'",
        "cutoff_rank = 2",
        "'END_OF_DAY'",
        "cutoff_rank = 3",
    ):
        assert fragment in coupling
    assert (
        "snapshot_time_at IS NOT NULL"
        in (snapshots["ck_balance_snapshots_snapshot_time_at_presence"][1])
    )
    for name in (
        "ck_balance_snapshots_balance_basis",
        "ck_balance_snapshots_boundary_mode",
        "ck_balance_snapshots_cutoff_rank",
        "ck_balance_snapshots_as_of_effective_at",
    ):
        assert snapshots[name][0] == "c"


def test_partial_unique_and_anchor_indexes(admin_conn: Connection) -> None:
    rows = admin_conn.execute(
        text("SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'app'")
    ).all()
    indexes = {r.indexname: r.indexdef for r in rows}
    assert indexes["ux_accounts_user_id_active_name"].endswith(
        "USING btree (user_id, lower((name)::text)) WHERE (NOT is_archived)"
    )
    assert "UNIQUE" in indexes["ux_accounts_user_id_active_name"]
    assert indexes["ux_categories_user_id_kind_active_name"].endswith(
        "USING btree (user_id, kind, lower((name)::text)) WHERE (NOT is_archived)"
    )
    assert indexes["ix_balance_snapshots_anchor"].endswith(
        "USING btree (user_id, account_id, normalized_effective_at DESC, cutoff_rank DESC, "
        "created_at DESC, id DESC)"
    )


def test_future_boundary_trigger_definition(admin_conn: Connection) -> None:
    function = admin_conn.execute(
        text(
            "SELECT pg_get_userbyid(p.proowner) AS owner, p.proconfig, p.prosecdef, "
            "has_function_privilege('fde_rls_user', p.oid, 'EXECUTE') AS rls_can_call "
            "FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = 'app' AND p.proname = 'trg_reject_future_snapshot_boundary'"
        )
    ).one()
    assert function.owner == "fde_migrator"
    assert function.proconfig == ['search_path=""']
    assert function.prosecdef is False  # SECURITY INVOKER
    assert function.rls_can_call is False  # EXECUTE revoked from PUBLIC; triggers still fire

    trigger = admin_conn.execute(
        text(
            "SELECT pg_get_triggerdef(t.oid) FROM pg_trigger t "
            "WHERE t.tgrelid = 'app.balance_snapshots'::regclass AND NOT t.tgisinternal"
        )
    ).scalar_one()
    assert trigger == (
        "CREATE TRIGGER balance_snapshots_reject_future_boundary BEFORE INSERT OR UPDATE "
        "ON app.balance_snapshots FOR EACH ROW EXECUTE FUNCTION "
        "app.trg_reject_future_snapshot_boundary()"
    )


# --- behaviour as fde_rls_user ---------------------------------------------------------------


@pytest.fixture
def two_users(admin_conn: Connection) -> tuple[str, str, str, str]:
    user_a, user_b = str(uuid.uuid4()), str(uuid.uuid4())
    account_a = admin_seed_account(admin_conn, user_a, "A main")
    account_b = admin_seed_account(admin_conn, user_b, "B main")
    for user_id, account_id in ((user_a, account_a), (user_b, account_b)):
        admin_conn.execute(INSERT_SNAPSHOT, snapshot_values(user_id, account_id))
        admin_conn.execute(
            text("INSERT INTO app.categories (user_id, name, kind) VALUES (:u, 'Pets', 'EXPENSE')"),
            {"u": user_id},
        )
    admin_conn.commit()
    return user_a, account_a, user_b, account_b


def test_api_role_without_set_local_role_is_denied(api_conn: Connection) -> None:
    for table in M3_TABLES:
        api_conn.rollback()
        with pytest.raises(DBAPIError) as exc:
            api_conn.execute(text(f"SELECT 1 FROM app.{table}"))  # noqa: S608  # fixed names
        assert sqlstate(exc) == INSUFFICIENT_PRIVILEGE
    api_conn.rollback()


@pytest.mark.parametrize("binding", [None, ""], ids=["unset", "empty"])
def test_unbound_rls_user_sees_nothing(
    api_conn: Connection, two_users: tuple[str, str, str, str], binding: str | None
) -> None:
    with rls_tx(api_conn, binding) as conn:
        for table in M3_TABLES:
            count = conn.execute(text(f"SELECT count(*) FROM app.{table}")).scalar_one()  # noqa: S608
            assert count == 0, table


def test_users_see_only_their_own_rows(
    api_conn: Connection, two_users: tuple[str, str, str, str]
) -> None:
    user_a, account_a, user_b, _account_b = two_users
    with rls_tx(api_conn, user_b) as conn:
        for table in M3_TABLES:
            owners = conn.execute(text(f"SELECT DISTINCT user_id::text FROM app.{table}")).all()  # noqa: S608
            assert owners == [(user_b,)], table
        # Direct lookups of A's ids return zero rows for B.
        assert (
            conn.execute(
                text("SELECT count(*) FROM app.accounts WHERE id = :id"), {"id": account_a}
            ).scalar_one()
            == 0
        )
        assert (
            conn.execute(
                text("SELECT count(*) FROM app.balance_snapshots WHERE account_id = :id"),
                {"id": account_a},
            ).scalar_one()
            == 0
        )
        # B cannot change A's rows (0 rows affected, not an error).
        renamed = conn.execute(
            text("UPDATE app.accounts SET name = 'pwned' WHERE id = :id"), {"id": account_a}
        )
        assert renamed.rowcount == 0
        archived = conn.execute(
            text("UPDATE app.categories SET is_archived = true WHERE user_id = :u"), {"u": user_a}
        )
        assert archived.rowcount == 0


@pytest.mark.parametrize("table", M3_TABLES)
def test_rls_user_cannot_delete(
    api_conn: Connection, two_users: tuple[str, str, str, str], table: str
) -> None:
    user_a = two_users[0]
    with pytest.raises(DBAPIError) as exc, rls_tx(api_conn, user_a) as conn:
        conn.execute(text(f"DELETE FROM app.{table}"))  # noqa: S608  # fixed names
    assert sqlstate(exc) == INSUFFICIENT_PRIVILEGE


def test_snapshots_are_immutable_for_rls_user(
    api_conn: Connection, two_users: tuple[str, str, str, str]
) -> None:
    user_a = two_users[0]
    with pytest.raises(DBAPIError) as exc, rls_tx(api_conn, user_a) as conn:
        conn.execute(text("UPDATE app.balance_snapshots SET balance_inr = 0"))
    assert sqlstate(exc) == INSUFFICIENT_PRIVILEGE


def test_insert_for_another_user_is_rejected_by_policy(
    api_conn: Connection, two_users: tuple[str, str, str, str]
) -> None:
    user_a, _, user_b, account_b = two_users
    with pytest.raises(DBAPIError) as exc, rls_tx(api_conn, user_a) as conn:
        conn.execute(
            text("INSERT INTO app.accounts (user_id, name, account_type) VALUES (:u, 'x', 'CASH')"),
            {"u": user_b},
        )
    assert sqlstate(exc) == INSUFFICIENT_PRIVILEGE  # new row violates row-level security
    with pytest.raises(DBAPIError) as exc, rls_tx(api_conn, user_a) as conn:
        conn.execute(INSERT_SNAPSHOT, snapshot_values(user_b, account_b))
    assert sqlstate(exc) == INSUFFICIENT_PRIVILEGE


def test_composite_fk_rejects_a_snapshot_on_another_users_account(
    api_conn: Connection, two_users: tuple[str, str, str, str]
) -> None:
    """B, correctly bound as B, points a snapshot at A's account id: the FK refuses it."""
    _, account_a, user_b, _ = two_users
    with pytest.raises(DBAPIError) as exc, rls_tx(api_conn, user_b) as conn:
        conn.execute(INSERT_SNAPSHOT, snapshot_values(user_b, account_a))
    assert sqlstate(exc) == FOREIGN_KEY_VIOLATION
    assert "fk_balance_snapshots_user_id_account_id_accounts" in str(exc.value.orig)


def test_composite_fk_holds_even_for_the_superuser(
    admin_conn: Connection, two_users: tuple[str, str, str, str]
) -> None:
    _, account_a, user_b, _ = two_users
    admin_conn.rollback()
    with pytest.raises(DBAPIError) as exc:
        admin_conn.execute(INSERT_SNAPSHOT, snapshot_values(user_b, account_a))
    assert sqlstate(exc) == FOREIGN_KEY_VIOLATION
    admin_conn.rollback()


def test_future_boundary_trigger_rejects_direct_sql_insert(
    api_conn: Connection, two_users: tuple[str, str, str, str]
) -> None:
    user_a, account_a, _, _ = two_users
    values = snapshot_values(
        user_a,
        account_a,
        boundary_mode="AS_OF_TIMESTAMP",
        cutoff_rank=2,
        snapshot_date="2026-01-01",
    )
    future_insert = text(
        "INSERT INTO app.balance_snapshots (user_id, account_id, balance_inr, boundary_mode, "
        "cutoff_rank, snapshot_date, snapshot_time_at, snapshot_timezone, "
        "normalized_effective_at) VALUES (:user_id, :account_id, 1, 'AS_OF_TIMESTAMP', 2, "
        "(now() + interval '1 minute')::date, now() + interval '1 minute', 'UTC', "
        "now() + interval '1 minute')"
    )
    with pytest.raises(DBAPIError) as exc, rls_tx(api_conn, user_a) as conn:
        conn.execute(future_insert, values)
    assert sqlstate(exc) == SNAPSHOT_BOUNDARY_IN_FUTURE
    assert "SNAPSHOT_BOUNDARY_IN_FUTURE" in str(exc.value.orig)

    # Within the 5-second tolerance the same insert is accepted.
    with rls_tx(api_conn, user_a) as conn:
        conn.execute(
            text(
                "INSERT INTO app.balance_snapshots (user_id, account_id, balance_inr, "
                "boundary_mode, cutoff_rank, snapshot_date, snapshot_time_at, "
                "snapshot_timezone, normalized_effective_at) VALUES (:user_id, :account_id, 1, "
                "'AS_OF_TIMESTAMP', 2, (now() + interval '2 seconds')::date, "
                "now() + interval '2 seconds', 'UTC', now() + interval '2 seconds')"
            ),
            values,
        )


def test_future_boundary_trigger_also_guards_updates(
    admin_conn: Connection, two_users: tuple[str, str, str, str]
) -> None:
    """Even the superuser (who bypasses RLS and grants) cannot move a boundary into the future."""
    user_a = two_users[0]
    admin_conn.rollback()
    with pytest.raises(DBAPIError) as exc:
        admin_conn.execute(
            text(
                "UPDATE app.balance_snapshots SET normalized_effective_at = now() + interval "
                "'1 day' WHERE user_id = :u"
            ),
            {"u": user_a},
        )
    assert sqlstate(exc) == SNAPSHOT_BOUNDARY_IN_FUTURE
    admin_conn.rollback()


@pytest.mark.parametrize(
    "overrides",
    [
        pytest.param({"cutoff_rank": 2}, id="end-of-day-with-rank-2"),
        pytest.param({"boundary_mode": "START_OF_DAY", "cutoff_rank": 3}, id="start-with-rank-3"),
        pytest.param({"cutoff_rank": 4}, id="rank-4"),
        pytest.param({"snapshot_time_at": "2026-01-01T10:00:00+00:00"}, id="time-on-end-of-day"),
        pytest.param(
            {"boundary_mode": "AS_OF_TIMESTAMP", "cutoff_rank": 2}, id="as-of-without-time"
        ),
        pytest.param(
            {
                "boundary_mode": "AS_OF_TIMESTAMP",
                "cutoff_rank": 2,
                "snapshot_time_at": "2026-01-01T10:00:00+00:00",
            },
            id="as-of-effective-mismatch",
        ),
        pytest.param({"balance_basis": "CLEARED"}, id="basis"),
    ],
)
def test_snapshot_check_constraints_reject_inconsistent_rows(
    api_conn: Connection, two_users: tuple[str, str, str, str], overrides: dict[str, object]
) -> None:
    user_a, account_a, _, _ = two_users
    with pytest.raises(DBAPIError) as exc, rls_tx(api_conn, user_a) as conn:
        conn.execute(INSERT_SNAPSHOT, snapshot_values(user_a, account_a, **overrides))
    assert sqlstate(exc) == CHECK_VIOLATION


def test_account_name_uniqueness_is_case_insensitive_among_active_rows(
    api_conn: Connection, two_users: tuple[str, str, str, str]
) -> None:
    user_a = two_users[0]
    insert = text("INSERT INTO app.accounts (user_id, name, account_type) VALUES (:u, :n, 'CASH')")
    with pytest.raises(DBAPIError) as exc, rls_tx(api_conn, user_a) as conn:
        conn.execute(insert, {"u": user_a, "n": "a MAIN"})
    assert sqlstate(exc) == "23505"
    # Archiving frees the name; B may always use it.
    with rls_tx(api_conn, user_a) as conn:
        conn.execute(text("UPDATE app.accounts SET is_archived = true WHERE name = 'A main'"))
        conn.execute(insert, {"u": user_a, "n": "a MAIN"})
