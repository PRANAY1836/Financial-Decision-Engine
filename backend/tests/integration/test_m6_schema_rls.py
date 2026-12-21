"""Milestone 6 in PostgreSQL 16: ownership, privileges, RLS, column-list FKs and CHECKs.

Behavioural checks connect as the runtime login role (``fde_api_role``) and
switch with ``SET LOCAL ROLE fde_rls_user`` exactly like the API does; seeding
and ON DELETE checks run as the bootstrap superuser.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from tests.integration.helpers import (
    CHECK_VIOLATION,
    FOREIGN_KEY_VIOLATION,
    INSUFFICIENT_PRIVILEGE,
    admin_seed_account,
    rls_tx,
    sqlstate,
)

pytestmark = pytest.mark.usefixtures("clean_profiles")

UNIQUE_VIOLATION = "23505"
M6_TABLES = (
    "savings_goals",
    "planned_savings_allocations",
    "csv_import_batches",
    "csv_import_rows",
)
POLICY_EXPR = (
    "(user_id = (NULLIF(current_setting('app.current_user_id'::text, true), ''::text))::uuid)"
)
ALL_PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER")
NO_PRIVILEGE_ROLES = (
    "fde_api_role",
    "fde_deletion_worker",
    "fde_deletion_operator",
    # fde_deletion_executor: SELECT, DELETE since Milestone 11 (test_m11_schema_rls.py).
    "fde_integrity_validator",
    "anon",
    "authenticated",
    "public",
)
FINGERPRINT = "f" * 64

INSERT_GOAL = text(
    "INSERT INTO app.savings_goals (id, user_id, name, target_amount_inr, dedicated_account_id, "
    "is_archived) VALUES (:id, :user_id, :name, :target_amount_inr, :dedicated_account_id, "
    ":is_archived)"
)
INSERT_ALLOCATION = text(
    "INSERT INTO app.planned_savings_allocations (id, user_id, goal_id, source_account_id, "
    "allocation_mode, allocation_date, amount_inr, status) VALUES (:id, :user_id, :goal_id, "
    ":source_account_id, :allocation_mode, :allocation_date, :amount_inr, :status)"
)
INSERT_BATCH = text(
    "INSERT INTO app.csv_import_batches (id, user_id, account_id, filename, file_sha256, status, "
    "total_rows, valid_rows, duplicate_rows, error_rows, imported_rows, committed_at) VALUES "
    "(:id, :user_id, :account_id, :filename, :file_sha256, :status, :total_rows, :valid_rows, "
    ":duplicate_rows, :error_rows, :imported_rows, :committed_at)"
)
INSERT_ROW = text(
    "INSERT INTO app.csv_import_rows (id, user_id, batch_id, row_number, row_fingerprint, status, "
    "parsed_txn_date, parsed_txn_type, parsed_amount_inr, parsed_merchant_or_title, "
    "parsed_category_id, error_message, created_transaction_id) VALUES (:id, :user_id, "
    ":batch_id, :row_number, :row_fingerprint, :status, :parsed_txn_date, :parsed_txn_type, "
    ":parsed_amount_inr, :parsed_merchant_or_title, :parsed_category_id, :error_message, "
    ":created_transaction_id)"
)


class Owner:
    """One user with an account, an EXPENSE category and an EXPENSE transaction."""

    def __init__(self, admin_conn: Connection) -> None:
        self.user_id = str(uuid.uuid4())
        self.account = admin_seed_account(admin_conn, self.user_id, "Account A")
        self.category = str(
            admin_conn.execute(
                text(
                    "INSERT INTO app.categories (user_id, name, kind) "
                    "VALUES (:u, 'Food', 'EXPENSE') RETURNING id"
                ),
                {"u": self.user_id},
            ).scalar_one()
        )
        self.transaction = str(
            admin_conn.execute(
                text(
                    "INSERT INTO app.transactions (user_id, account_id, txn_type, direction, "
                    "amount_inr, txn_date, merchant_or_title) VALUES (:u, :a, 'EXPENSE', 'DEBIT', "
                    "'250.00', '2026-03-01', 'Swiggy') RETURNING id"
                ),
                {"u": self.user_id, "a": self.account},
            ).scalar_one()
        )
        admin_conn.commit()


@pytest.fixture
def owner(admin_conn: Connection) -> Owner:
    return Owner(admin_conn)


@pytest.fixture
def other(admin_conn: Connection) -> Owner:
    return Owner(admin_conn)


def goal_row(owner: Owner, **overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "id": str(uuid.uuid4()),
        "user_id": owner.user_id,
        "name": f"Goal {uuid.uuid4().hex[:8]}",
        "target_amount_inr": "300000.00",
        "dedicated_account_id": None,
        "is_archived": False,
    }
    values.update(overrides)
    return values


def allocation_row(owner: Owner, goal_id: str, **overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "id": str(uuid.uuid4()),
        "user_id": owner.user_id,
        "goal_id": goal_id,
        "source_account_id": None,
        "allocation_mode": "EARMARK",
        "allocation_date": "2026-04-01",
        "amount_inr": "5000.00",
        "status": "PLANNED",
    }
    values.update(overrides)
    return values


def batch_row(owner: Owner, **overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "id": str(uuid.uuid4()),
        "user_id": owner.user_id,
        "account_id": owner.account,
        "filename": "march.csv",
        "file_sha256": "a" * 64,
        "status": "PREVIEWED",
        "total_rows": 3,
        "valid_rows": 1,
        "duplicate_rows": 1,
        "error_rows": 1,
        "imported_rows": 0,
        "committed_at": None,
    }
    values.update(overrides)
    return values


def import_row(owner: Owner, batch_id: str, **overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "id": str(uuid.uuid4()),
        "user_id": owner.user_id,
        "batch_id": batch_id,
        "row_number": 1,
        "row_fingerprint": FINGERPRINT,
        "status": "VALID",
        "parsed_txn_date": "2026-03-01",
        "parsed_txn_type": "EXPENSE",
        "parsed_amount_inr": "250.00",
        "parsed_merchant_or_title": "Swiggy",
        "parsed_category_id": None,
        "error_message": None,
        "created_transaction_id": None,
    }
    values.update(overrides)
    return values


def error_row(owner: Owner, batch_id: str, **overrides: Any) -> dict[str, Any]:
    cleared = {
        "status": "ERROR",
        "parsed_txn_date": None,
        "parsed_txn_type": None,
        "parsed_amount_inr": None,
        "parsed_merchant_or_title": None,
        "error_message": "Title is missing.",
    }
    return import_row(owner, batch_id, **(cleared | overrides))


def admin_insert(admin_conn: Connection, statement: Any, values: dict[str, Any]) -> None:
    admin_conn.rollback()
    admin_conn.execute(statement, values)
    admin_conn.commit()


def expect_violation(
    conn: Connection, user_id: str | None, code: str, statement: Any, values: Any
) -> pytest.ExceptionInfo[DBAPIError]:
    with pytest.raises(DBAPIError) as exc, rls_tx(conn, user_id):
        conn.execute(statement, values)
    assert sqlstate(exc) == code, exc.value
    return exc


def _privileges(admin_conn: Connection, role: str, table: str) -> set[str]:
    return {
        privilege
        for privilege in ALL_PRIVILEGES
        if admin_conn.execute(
            text("SELECT has_table_privilege(:r, :t, :p)"),
            {"r": role, "t": f"app.{table}", "p": privilege},
        ).scalar_one()
    }


def _foreign_keys(admin_conn: Connection, table: str) -> dict[str, tuple[str, str, list[str]]]:
    rows = admin_conn.execute(
        text(
            "SELECT c.conname, pg_get_constraintdef(c.oid) AS definition, c.confdeltype, "
            "ARRAY(SELECT a.attname::text FROM unnest(coalesce(c.confdelsetcols, '{}')) k(attnum) "
            "JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.attnum) AS set_cols "
            "FROM pg_constraint c WHERE c.conrelid = CAST(:t AS regclass) AND c.contype = 'f'"
        ),
        {"t": f"app.{table}"},
    ).all()
    return {r.conname: (r.definition, r.confdeltype, list(r.set_cols)) for r in rows}


def _profile_fk(table: str) -> dict[str, tuple[str, str, list[str]]]:
    return {
        f"fk_{table}_user_id_user_profiles": (
            "FOREIGN KEY (user_id) REFERENCES app.user_profiles(user_id)",
            "a",
            [],
        )
    }


# --- catalog ---------------------------------------------------------------------------------


def test_tables_owned_by_migrator_with_forced_rls(admin_conn: Connection) -> None:
    rows = admin_conn.execute(
        text(
            "SELECT c.relname, pg_get_userbyid(c.relowner) AS owner, "
            "c.relrowsecurity, c.relforcerowsecurity "
            "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'app' AND c.relkind = 'r' AND c.relname = ANY(:t)"
        ),
        {"t": list(M6_TABLES)},
    ).all()
    assert {
        r.relname: (r.owner, r.relrowsecurity, r.relforcerowsecurity) for r in rows
    } == dict.fromkeys(M6_TABLES, ("fde_migrator", True, True))


def test_no_relation_in_public(admin_conn: Connection) -> None:
    count = admin_conn.execute(
        text(
            "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public'"
        )
    ).scalar_one()
    assert count == 0


def test_policies_are_fail_closed(admin_conn: Connection) -> None:
    rows = admin_conn.execute(
        text(
            "SELECT tablename, policyname, permissive, roles::text[] AS roles, cmd, qual, "
            "with_check FROM pg_policies WHERE schemaname = 'app' AND tablename = ANY(:t)"
            # The purge executor's policies (Milestone 11) are checked in test_m11_schema_rls.py.
            " AND policyname NOT LIKE '%\\_deletion\\_executor'"
        ),
        {"t": list(M6_TABLES)},
    ).all()
    assert {(r.tablename, r.policyname) for r in rows} == {
        (t, f"{t}_owner_isolation") for t in M6_TABLES
    }
    for r in rows:
        assert (r.permissive, r.roles, r.cmd, r.qual, r.with_check) == (
            "PERMISSIVE",
            ["fde_rls_user"],
            "ALL",
            POLICY_EXPR,
            POLICY_EXPR,
        )


@pytest.mark.parametrize("table", M6_TABLES)
def test_rls_user_has_no_delete(admin_conn: Connection, table: str) -> None:
    assert _privileges(admin_conn, "fde_rls_user", table) == {"SELECT", "INSERT", "UPDATE"}


@pytest.mark.parametrize("role", NO_PRIVILEGE_ROLES)
def test_other_roles_have_no_table_privileges(admin_conn: Connection, role: str) -> None:
    for table in M6_TABLES:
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


def test_savings_foreign_keys(admin_conn: Connection) -> None:
    assert _foreign_keys(admin_conn, "savings_goals") == _profile_fk("savings_goals") | {
        "fk_savings_goals_user_id_dedicated_account_id_accounts": (
            "FOREIGN KEY (user_id, dedicated_account_id) REFERENCES app.accounts(user_id, id) "
            "ON DELETE SET NULL (dedicated_account_id)",
            "n",
            ["dedicated_account_id"],
        ),
    }
    assert _foreign_keys(admin_conn, "planned_savings_allocations") == _profile_fk(
        "planned_savings_allocations"
    ) | {
        "fk_planned_savings_allocations_user_id_goal_id_savings_goals": (
            "FOREIGN KEY (user_id, goal_id) REFERENCES app.savings_goals(user_id, id)",
            "a",
            [],
        ),
        "fk_planned_savings_allocations_user_id_source_acct_id_accounts": (
            "FOREIGN KEY (user_id, source_account_id) REFERENCES app.accounts(user_id, id) "
            "ON DELETE SET NULL (source_account_id)",
            "n",
            ["source_account_id"],
        ),
    }


def test_import_foreign_keys(admin_conn: Connection) -> None:
    assert _foreign_keys(admin_conn, "csv_import_batches") == _profile_fk("csv_import_batches") | {
        "fk_csv_import_batches_user_id_account_id_accounts": (
            "FOREIGN KEY (user_id, account_id) REFERENCES app.accounts(user_id, id)",
            "a",
            [],
        ),
    }
    assert _foreign_keys(admin_conn, "csv_import_rows") == _profile_fk("csv_import_rows") | {
        "fk_csv_import_rows_user_id_batch_id_csv_import_batches": (
            "FOREIGN KEY (user_id, batch_id) REFERENCES app.csv_import_batches(user_id, id)",
            "a",
            [],
        ),
        "fk_csv_import_rows_user_id_parsed_category_id_categories": (
            "FOREIGN KEY (user_id, parsed_category_id) REFERENCES app.categories(user_id, id) "
            "ON DELETE SET NULL (parsed_category_id)",
            "n",
            ["parsed_category_id"],
        ),
        "fk_csv_import_rows_user_id_created_txn_id_transactions": (
            "FOREIGN KEY (user_id, created_transaction_id) "
            "REFERENCES app.transactions(user_id, id) "
            "ON DELETE SET NULL (created_transaction_id)",
            "n",
            ["created_transaction_id"],
        ),
    }


def test_transactions_import_batch_column_and_fk(admin_conn: Connection) -> None:
    column = admin_conn.execute(
        text(
            "SELECT data_type, is_nullable, column_default FROM information_schema.columns "
            "WHERE table_schema = 'app' AND table_name = 'transactions' "
            "AND column_name = 'import_batch_id'"
        )
    ).one()
    assert tuple(column) == ("uuid", "YES", None)
    fks = _foreign_keys(admin_conn, "transactions")
    assert fks["fk_transactions_user_id_import_batch_id_csv_import_batches"] == (
        "FOREIGN KEY (user_id, import_batch_id) REFERENCES app.csv_import_batches(user_id, id) "
        "ON DELETE SET NULL (import_batch_id)",
        "n",
        ["import_batch_id"],
    )
    # The Milestone 4 category FK is untouched.
    assert fks["fk_transactions_user_id_category_id_categories"][1:] == ("n", ["category_id"])


def test_indexes(admin_conn: Connection) -> None:
    rows: dict[str, str] = dict(
        admin_conn.execute(
            text(
                "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'app' "
                "AND tablename = ANY(:t) AND indexname LIKE ANY (ARRAY['ux_%', 'ix_%'])"
            ),
            {"t": list(M6_TABLES)},
        ).all()
    )
    assert rows == {
        "ux_savings_goals_user_id_active_name": (
            "CREATE UNIQUE INDEX ux_savings_goals_user_id_active_name ON app.savings_goals "
            "USING btree (user_id, lower((name)::text)) WHERE (NOT is_archived)"
        ),
        "ix_planned_savings_allocations_user_id_allocation_date": (
            "CREATE INDEX ix_planned_savings_allocations_user_id_allocation_date "
            "ON app.planned_savings_allocations USING btree (user_id, allocation_date, id)"
        ),
        "ix_csv_import_rows_user_id_row_fingerprint": (
            "CREATE INDEX ix_csv_import_rows_user_id_row_fingerprint ON app.csv_import_rows "
            "USING btree (user_id, row_fingerprint)"
        ),
    }
    unique = admin_conn.execute(
        text(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conname = 'uq_csv_import_rows_user_id_batch_id_row_number'"
        )
    ).scalar_one()
    assert unique == "UNIQUE (user_id, batch_id, row_number)"


def test_m6_constraint_names_fit_the_identifier_limit(admin_conn: Connection) -> None:
    names = list(
        admin_conn.execute(
            text(
                "SELECT conname FROM pg_constraint WHERE conrelid = ANY(ARRAY["
                "'app.savings_goals'::regclass, 'app.planned_savings_allocations'::regclass, "
                "'app.csv_import_batches'::regclass, 'app.csv_import_rows'::regclass]) "
                "UNION ALL SELECT conname FROM pg_constraint "
                "WHERE conname = 'fk_transactions_user_id_import_batch_id_csv_import_batches'"
            )
        ).scalars()
    )
    assert len(names) == 39
    # Truncated names would end exactly at 63 bytes; every M6 name is shorter.
    assert all(len(name) < 63 for name in names)


# --- RLS behaviour ---------------------------------------------------------------------------


def _seed_all(conn: Connection, owner: Owner) -> dict[str, str]:
    goal = goal_row(owner)
    batch = batch_row(owner)
    conn.execute(INSERT_GOAL, goal)
    conn.execute(INSERT_ALLOCATION, allocation_row(owner, goal["id"]))
    conn.execute(INSERT_BATCH, batch)
    conn.execute(INSERT_ROW, import_row(owner, batch["id"]))
    return {"goal": goal["id"], "batch": batch["id"]}


def test_owner_writes_and_reads_only_own_rows(
    api_conn: Connection, owner: Owner, other: Owner
) -> None:
    with rls_tx(api_conn, owner.user_id):
        _seed_all(api_conn, owner)
    with rls_tx(api_conn, other.user_id):
        _seed_all(api_conn, other)
    for table in M6_TABLES:
        with rls_tx(api_conn, owner.user_id):
            users = set(
                api_conn.execute(text(f"SELECT DISTINCT user_id::text FROM app.{table}")).scalars()  # noqa: S608
            )
        assert users == {owner.user_id}, table
        # No user bound: the predicate is NULL and nothing is visible.
        with rls_tx(api_conn, None):
            count = api_conn.execute(text(f"SELECT count(*) FROM app.{table}")).scalar_one()  # noqa: S608
        assert count == 0, table


def test_writes_for_another_user_are_rejected_by_with_check(
    api_conn: Connection, owner: Owner, other: Owner
) -> None:
    rls_violation = "42501"
    expect_violation(api_conn, owner.user_id, rls_violation, INSERT_GOAL, goal_row(other))
    expect_violation(api_conn, owner.user_id, rls_violation, INSERT_BATCH, batch_row(other))
    expect_violation(api_conn, None, rls_violation, INSERT_GOAL, goal_row(owner))


def test_updates_cannot_move_rows_to_another_user(
    api_conn: Connection, owner: Owner, other: Owner
) -> None:
    with rls_tx(api_conn, owner.user_id):
        ids = _seed_all(api_conn, owner)
    for table, row_id in (("savings_goals", ids["goal"]), ("csv_import_batches", ids["batch"])):
        expect_violation(
            api_conn,
            owner.user_id,
            "42501",
            text(f"UPDATE app.{table} SET user_id = :u WHERE id = :id"),  # noqa: S608
            {"u": other.user_id, "id": row_id},
        )


def test_composite_fks_block_cross_tenant_references(
    api_conn: Connection, owner: Owner, other: Owner
) -> None:
    with rls_tx(api_conn, other.user_id):
        theirs = _seed_all(api_conn, other)
    with rls_tx(api_conn, owner.user_id):
        mine = _seed_all(api_conn, owner)
    cases: list[tuple[Any, dict[str, Any]]] = [
        (INSERT_GOAL, goal_row(owner, dedicated_account_id=other.account)),
        (INSERT_ALLOCATION, allocation_row(owner, theirs["goal"])),
        (INSERT_ALLOCATION, allocation_row(owner, mine["goal"], source_account_id=other.account)),
        (INSERT_BATCH, batch_row(owner, account_id=other.account)),
        (INSERT_ROW, import_row(owner, theirs["batch"], row_number=9)),
        (
            INSERT_ROW,
            import_row(owner, mine["batch"], row_number=9, parsed_category_id=other.category),
        ),
        (
            INSERT_ROW,
            import_row(
                owner,
                mine["batch"],
                row_number=9,
                status="IMPORTED",
                created_transaction_id=other.transaction,
            ),
        ),
    ]
    for statement, values in cases:
        expect_violation(api_conn, owner.user_id, FOREIGN_KEY_VIOLATION, statement, values)
    expect_violation(
        api_conn,
        owner.user_id,
        FOREIGN_KEY_VIOLATION,
        text("UPDATE app.transactions SET import_batch_id = :b WHERE id = :t"),
        {"b": theirs["batch"], "t": owner.transaction},
    )


@pytest.mark.parametrize("table", M6_TABLES)
def test_rls_user_cannot_delete(api_conn: Connection, owner: Owner, table: str) -> None:
    with rls_tx(api_conn, owner.user_id):
        _seed_all(api_conn, owner)
    expect_violation(
        api_conn,
        owner.user_id,
        INSUFFICIENT_PRIVILEGE,
        text(f"DELETE FROM app.{table}"),  # noqa: S608
        {},
    )


def test_goal_names_are_unique_among_active_goals(api_conn: Connection, owner: Owner) -> None:
    with rls_tx(api_conn, owner.user_id):
        api_conn.execute(INSERT_GOAL, goal_row(owner, name="Car", is_archived=True))
        api_conn.execute(INSERT_GOAL, goal_row(owner, name="Car", is_archived=True))
        api_conn.execute(INSERT_GOAL, goal_row(owner, name="Car"))
    exc = expect_violation(
        api_conn,
        owner.user_id,
        UNIQUE_VIOLATION,
        INSERT_GOAL,
        goal_row(owner, name=" car".strip().upper()),
    )
    assert "ux_savings_goals_user_id_active_name" in str(exc.value.orig)


# --- CHECK constraints -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"target_amount_inr": "0.00"}, "ck_savings_goals_target_amount_inr_positive"),
        ({"target_amount_inr": "-1.00"}, "ck_savings_goals_target_amount_inr_positive"),
    ],
)
def test_goal_checks(
    api_conn: Connection, owner: Owner, overrides: dict[str, Any], constraint: str
) -> None:
    exc = expect_violation(
        api_conn, owner.user_id, CHECK_VIOLATION, INSERT_GOAL, goal_row(owner, **overrides)
    )
    assert constraint in str(exc.value.orig)


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"allocation_mode": "TRANSFER"}, "ck_planned_savings_allocations_allocation_mode"),
        ({"amount_inr": "0.00"}, "ck_planned_savings_allocations_amount_inr_positive"),
        ({"status": "DONE"}, "ck_planned_savings_allocations_status"),
    ],
)
def test_allocation_checks(
    api_conn: Connection, owner: Owner, overrides: dict[str, Any], constraint: str
) -> None:
    goal = goal_row(owner)
    with rls_tx(api_conn, owner.user_id):
        api_conn.execute(INSERT_GOAL, goal)
    exc = expect_violation(
        api_conn,
        owner.user_id,
        CHECK_VIOLATION,
        INSERT_ALLOCATION,
        allocation_row(owner, goal["id"], **overrides),
    )
    assert constraint in str(exc.value.orig)


def test_allocation_defaults(api_conn: Connection, owner: Owner) -> None:
    goal = goal_row(owner)
    with rls_tx(api_conn, owner.user_id):
        api_conn.execute(INSERT_GOAL, goal)
        row = api_conn.execute(
            text(
                "INSERT INTO app.planned_savings_allocations (user_id, goal_id, allocation_date, "
                "amount_inr) VALUES (:u, :g, '2026-04-01', '1.00') "
                "RETURNING allocation_mode, status"
            ),
            {"u": owner.user_id, "g": goal["id"]},
        ).one()
    assert tuple(row) == ("EARMARK", "PLANNED")


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"status": "DONE"}, "ck_csv_import_batches_status"),
        (
            {"total_rows": -1, "valid_rows": 0, "duplicate_rows": 0, "error_rows": 0},
            "ck_csv_import_batches_row_counts",  # reported first: CHECKs run in name order
        ),
        ({"valid_rows": -1, "duplicate_rows": 3}, "ck_csv_import_batches_row_counts"),
        (
            {"duplicate_rows": -1, "valid_rows": 3},
            "ck_csv_import_batches_duplicate_rows_non_negative",
        ),
        ({"error_rows": -1, "valid_rows": 3}, "ck_csv_import_batches_error_rows_non_negative"),
        ({"imported_rows": -1}, "ck_csv_import_batches_imported_rows_non_negative"),
        ({"total_rows": 4}, "ck_csv_import_batches_row_counts"),
        ({"imported_rows": 2}, "ck_csv_import_batches_row_counts"),
        ({"status": "COMMITTED"}, "ck_csv_import_batches_committed_at"),
        ({"committed_at": "2026-03-01T10:00:00Z"}, "ck_csv_import_batches_committed_at"),
        (
            {"status": "FAILED", "committed_at": "2026-03-01T10:00:00Z"},
            "ck_csv_import_batches_committed_at",
        ),
    ],
)
def test_batch_checks(
    api_conn: Connection, owner: Owner, overrides: dict[str, Any], constraint: str
) -> None:
    exc = expect_violation(
        api_conn, owner.user_id, CHECK_VIOLATION, INSERT_BATCH, batch_row(owner, **overrides)
    )
    assert constraint in str(exc.value.orig)


def test_batch_check_definitions(admin_conn: Connection) -> None:
    # total/valid < 0 always break the counter CHECK too, so the definitions are checked here.
    rows: dict[str, str] = dict(
        admin_conn.execute(
            text(
                "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conrelid = 'app.csv_import_batches'::regclass AND contype = 'c'"
            )
        ).all()
    )
    assert rows == {
        "ck_csv_import_batches_status": (
            "CHECK (((status)::text = ANY ((ARRAY['PREVIEWED'::character varying, "
            "'COMMITTED'::character varying, 'FAILED'::character varying])::text[])))"
        ),
        "ck_csv_import_batches_total_rows_non_negative": "CHECK ((total_rows >= 0))",
        "ck_csv_import_batches_valid_rows_non_negative": "CHECK ((valid_rows >= 0))",
        "ck_csv_import_batches_duplicate_rows_non_negative": "CHECK ((duplicate_rows >= 0))",
        "ck_csv_import_batches_error_rows_non_negative": "CHECK ((error_rows >= 0))",
        "ck_csv_import_batches_imported_rows_non_negative": "CHECK ((imported_rows >= 0))",
        "ck_csv_import_batches_row_counts": (
            "CHECK (((((valid_rows + duplicate_rows) + error_rows) = total_rows) "
            "AND (imported_rows <= valid_rows)))"
        ),
        "ck_csv_import_batches_committed_at": (
            "CHECK (((((status)::text = 'COMMITTED'::text) AND (committed_at IS NOT NULL)) OR "
            "(((status)::text <> 'COMMITTED'::text) AND (committed_at IS NULL))))"
        ),
    }


def test_valid_batch_states(api_conn: Connection, owner: Owner) -> None:
    with rls_tx(api_conn, owner.user_id):
        api_conn.execute(INSERT_BATCH, batch_row(owner))
        api_conn.execute(INSERT_BATCH, batch_row(owner, status="FAILED"))
        api_conn.execute(
            INSERT_BATCH,
            batch_row(owner, status="COMMITTED", imported_rows=1, committed_at="2026-03-01T10:00Z"),
        )
        defaults = api_conn.execute(
            text(
                "INSERT INTO app.csv_import_batches (user_id, account_id, filename, file_sha256) "
                "VALUES (:u, :a, 'x.csv', :h) RETURNING status, total_rows, imported_rows"
            ),
            {"u": owner.user_id, "a": owner.account, "h": "c" * 64},
        ).one()
    assert tuple(defaults) == ("PREVIEWED", 0, 0)


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"row_number": 0}, "ck_csv_import_rows_row_number_positive"),
        ({"status": "PENDING"}, "ck_csv_import_rows_status"),
        ({"parsed_txn_type": "TRANSFER_OUT"}, "ck_csv_import_rows_parsed_txn_type"),
        ({"parsed_amount_inr": "0.00"}, "ck_csv_import_rows_parsed_amount_inr_positive"),
        ({"parsed_txn_date": None}, "ck_csv_import_rows_parsed_fields"),
        ({"parsed_txn_type": None}, "ck_csv_import_rows_parsed_fields"),
        ({"parsed_amount_inr": None}, "ck_csv_import_rows_parsed_fields"),
        ({"parsed_merchant_or_title": None}, "ck_csv_import_rows_parsed_fields"),
        ({"status": "ERROR"}, "ck_csv_import_rows_parsed_fields"),  # no error_message
        ({"status": "SKIPPED", "parsed_amount_inr": None}, "ck_csv_import_rows_parsed_fields"),
        ({"created_transaction_id": "TXN"}, "ck_csv_import_rows_created_transaction"),
        (
            {"status": "SKIPPED", "created_transaction_id": "TXN"},
            "ck_csv_import_rows_created_transaction",
        ),
    ],
)
def test_row_checks(
    api_conn: Connection, owner: Owner, overrides: dict[str, Any], constraint: str
) -> None:
    batch = batch_row(owner)
    with rls_tx(api_conn, owner.user_id):
        api_conn.execute(INSERT_BATCH, batch)
    if overrides.get("created_transaction_id") == "TXN":
        overrides = overrides | {"created_transaction_id": owner.transaction}
    exc = expect_violation(
        api_conn,
        owner.user_id,
        CHECK_VIOLATION,
        INSERT_ROW,
        import_row(owner, batch["id"], **overrides),
    )
    assert constraint in str(exc.value.orig)


def test_valid_row_states_and_unique_row_number(api_conn: Connection, owner: Owner) -> None:
    batch = batch_row(owner)
    with rls_tx(api_conn, owner.user_id):
        api_conn.execute(INSERT_BATCH, batch)
        api_conn.execute(INSERT_ROW, import_row(owner, batch["id"], row_number=1))
        api_conn.execute(INSERT_ROW, error_row(owner, batch["id"], row_number=2))
        api_conn.execute(
            INSERT_ROW,
            import_row(
                owner,
                batch["id"],
                row_number=3,
                status="DUPLICATE",
                error_message="Matches an existing transaction on this account.",
            ),
        )
        api_conn.execute(
            INSERT_ROW,
            import_row(
                owner,
                batch["id"],
                row_number=4,
                status="IMPORTED",
                created_transaction_id=owner.transaction,
            ),
        )
        api_conn.execute(INSERT_ROW, import_row(owner, batch["id"], row_number=5, status="SKIPPED"))
        # The same fingerprint may repeat (it is indexed, not unique).
        api_conn.execute(INSERT_ROW, import_row(owner, batch["id"], row_number=6))
    exc = expect_violation(
        api_conn, owner.user_id, UNIQUE_VIOLATION, INSERT_ROW, import_row(owner, batch["id"])
    )
    assert "uq_csv_import_rows_user_id_batch_id_row_number" in str(exc.value.orig)


# --- ON DELETE SET NULL (column list) --------------------------------------------------------


def test_deleting_parents_clears_only_the_listed_column(
    admin_conn: Connection, owner: Owner
) -> None:
    second_account = admin_seed_account(admin_conn, owner.user_id, "Account B")
    goal = goal_row(owner, dedicated_account_id=second_account)
    allocation = allocation_row(owner, goal["id"], source_account_id=second_account)
    batch = batch_row(owner)
    row = import_row(
        owner,
        batch["id"],
        status="IMPORTED",
        parsed_category_id=owner.category,
        created_transaction_id=owner.transaction,
    )
    admin_insert(admin_conn, INSERT_GOAL, goal)
    admin_insert(admin_conn, INSERT_ALLOCATION, allocation)
    admin_insert(admin_conn, INSERT_BATCH, batch)
    admin_insert(admin_conn, INSERT_ROW, row)
    admin_conn.execute(
        text("UPDATE app.transactions SET import_batch_id = :b WHERE id = :t"),
        {"b": batch["id"], "t": owner.transaction},
    )
    admin_conn.commit()

    # Deleting the category also clears transactions.category_id (Milestone 4 FK).
    admin_conn.execute(text("DELETE FROM app.categories WHERE id = :id"), {"id": owner.category})
    admin_conn.execute(text("DELETE FROM app.accounts WHERE id = :id"), {"id": second_account})
    admin_conn.execute(
        text("DELETE FROM app.transactions WHERE id = :id"), {"id": owner.transaction}
    )
    admin_conn.commit()

    goal_after = admin_conn.execute(
        text("SELECT user_id::text, dedicated_account_id FROM app.savings_goals WHERE id = :id"),
        {"id": goal["id"]},
    ).one()
    allocation_after = admin_conn.execute(
        text(
            "SELECT user_id::text, goal_id::text, source_account_id "
            "FROM app.planned_savings_allocations WHERE id = :id"
        ),
        {"id": allocation["id"]},
    ).one()
    row_after = admin_conn.execute(
        text(
            "SELECT user_id::text, batch_id::text, status, parsed_category_id, "
            "created_transaction_id FROM app.csv_import_rows WHERE id = :id"
        ),
        {"id": row["id"]},
    ).one()
    admin_conn.rollback()
    assert tuple(goal_after) == (owner.user_id, None)
    assert tuple(allocation_after) == (owner.user_id, goal["id"], None)
    assert tuple(row_after) == (owner.user_id, batch["id"], "IMPORTED", None, None)


def test_deleting_a_batch_clears_transactions_import_batch_id(
    admin_conn: Connection, owner: Owner
) -> None:
    batch = batch_row(owner)
    admin_insert(admin_conn, INSERT_BATCH, batch)
    admin_conn.execute(
        text("UPDATE app.transactions SET import_batch_id = :b WHERE id = :t"),
        {"b": batch["id"], "t": owner.transaction},
    )
    admin_conn.execute(
        text("DELETE FROM app.csv_import_batches WHERE id = :id"), {"id": batch["id"]}
    )
    admin_conn.commit()
    after = admin_conn.execute(
        text("SELECT user_id::text, import_batch_id, status FROM app.transactions WHERE id = :id"),
        {"id": owner.transaction},
    ).one()
    admin_conn.rollback()
    assert tuple(after) == (owner.user_id, None, "POSTED")


def test_a_goal_with_allocations_and_a_batch_with_rows_cannot_be_deleted(
    admin_conn: Connection, owner: Owner
) -> None:
    goal = goal_row(owner)
    batch = batch_row(owner)
    admin_insert(admin_conn, INSERT_GOAL, goal)
    admin_insert(admin_conn, INSERT_ALLOCATION, allocation_row(owner, goal["id"]))
    admin_insert(admin_conn, INSERT_BATCH, batch)
    admin_insert(admin_conn, INSERT_ROW, import_row(owner, batch["id"]))
    for table, row_id in (("savings_goals", goal["id"]), ("csv_import_batches", batch["id"])):
        with pytest.raises(DBAPIError) as exc:
            admin_conn.execute(text(f"DELETE FROM app.{table} WHERE id = :id"), {"id": row_id})  # noqa: S608
        admin_conn.rollback()
        assert sqlstate(exc) == FOREIGN_KEY_VIOLATION
