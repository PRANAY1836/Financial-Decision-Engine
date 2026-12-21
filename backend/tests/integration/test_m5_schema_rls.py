"""Milestone 5 in PostgreSQL 16: ownership, privileges, RLS, column-list FKs, status coupling.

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
M5_TABLES = ("budgets", "recurring_rules", "scheduled_occurrences")
RLS_PRIVILEGES = {
    "budgets": {"SELECT", "INSERT", "UPDATE", "DELETE"},
    "recurring_rules": {"SELECT", "INSERT", "UPDATE"},
    "scheduled_occurrences": {"SELECT", "INSERT", "UPDATE"},
}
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

INSERT_RULE = text(
    "INSERT INTO app.recurring_rules (id, user_id, account_id, category_id, title, rule_type, "
    "amount_inr, certainty, cadence, anchor_date, end_date) VALUES (:id, :user_id, :account_id, "
    ":category_id, :title, :rule_type, :amount_inr, :certainty, :cadence, :anchor_date, :end_date)"
)
INSERT_OCCURRENCE = text(
    "INSERT INTO app.scheduled_occurrences (id, user_id, rule_id, account_id, category_id, title, "
    "occurrence_type, expected_date, expected_amount_inr, certainty, status, "
    "matched_transaction_id, settled_date, settled_amount_inr, settlement_timezone, settled_at) "
    "VALUES (:id, :user_id, :rule_id, :account_id, :category_id, :title, :occurrence_type, "
    ":expected_date, :expected_amount_inr, :certainty, :status, :matched_transaction_id, "
    ":settled_date, :settled_amount_inr, :settlement_timezone, :settled_at)"
)
INSERT_BUDGET = text(
    "INSERT INTO app.budgets (user_id, category_id, month_start, limit_inr) "
    "VALUES (:user_id, :category_id, :month_start, :limit_inr)"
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
                    "VALUES (:u, 'Rent', 'EXPENSE') RETURNING id"
                ),
                {"u": self.user_id},
            ).scalar_one()
        )
        self.transaction = str(
            admin_conn.execute(
                text(
                    "INSERT INTO app.transactions (user_id, account_id, txn_type, direction, "
                    "amount_inr, txn_date, merchant_or_title) VALUES (:u, :a, 'EXPENSE', 'DEBIT', "
                    "'25000.00', '2026-03-01', 'Rent') RETURNING id"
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


def rule_row(owner: Owner, **overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "id": str(uuid.uuid4()),
        "user_id": owner.user_id,
        "account_id": owner.account,
        "category_id": None,
        "title": "Rent",
        "rule_type": "EXPENSE",
        "amount_inr": "25000.00",
        "certainty": None,
        "cadence": "MONTHLY",
        "anchor_date": "2026-01-31",
        "end_date": None,
    }
    values.update(overrides)
    return values


def occurrence_row(owner: Owner, **overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "id": str(uuid.uuid4()),
        "user_id": owner.user_id,
        "rule_id": None,
        "account_id": owner.account,
        "category_id": None,
        "title": "Rent",
        "occurrence_type": "EXPENSE",
        "expected_date": "2026-03-01",
        "expected_amount_inr": "25000.00",
        "certainty": None,
        "status": "PENDING",
        "matched_transaction_id": None,
        "settled_date": None,
        "settled_amount_inr": None,
        "settlement_timezone": None,
        "settled_at": None,
    }
    values.update(overrides)
    return values


def settled_with_txn(owner: Owner, **overrides: Any) -> dict[str, Any]:
    settled = {
        "status": "SETTLED_WITH_TXN",
        "matched_transaction_id": owner.transaction,
        "settled_date": "2026-03-01",
        "settled_amount_inr": "25000.00",
        "settled_at": "2026-03-01T10:00:00Z",
    }
    return occurrence_row(owner, **(settled | overrides))


def settled_manual(owner: Owner, **overrides: Any) -> dict[str, Any]:
    settled = {
        "status": "SETTLED_MANUAL_NO_TXN",
        "settled_date": "2026-03-01",
        "settled_amount_inr": "25000.00",
        "settlement_timezone": "Asia/Kolkata",
        "settled_at": "2026-03-01T10:00:00Z",
    }
    return occurrence_row(owner, **(settled | overrides))


def admin_insert(admin_conn: Connection, statement: Any, values: dict[str, Any]) -> None:
    admin_conn.rollback()
    admin_conn.execute(statement, values)
    admin_conn.commit()


def expect_violation(
    conn: Connection, user_id: str | None, code: str, statement: Any, values: Any
) -> None:
    with pytest.raises(DBAPIError) as exc, rls_tx(conn, user_id):
        conn.execute(statement, values)
    assert sqlstate(exc) == code, exc.value


def _privileges(admin_conn: Connection, role: str, table: str) -> set[str]:
    return {
        privilege
        for privilege in ALL_PRIVILEGES
        if admin_conn.execute(
            text("SELECT has_table_privilege(:r, :t, :p)"),
            {"r": role, "t": f"app.{table}", "p": privilege},
        ).scalar_one()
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
        {"t": list(M5_TABLES)},
    ).all()
    assert {
        r.relname: (r.owner, r.relrowsecurity, r.relforcerowsecurity) for r in rows
    } == dict.fromkeys(M5_TABLES, ("fde_migrator", True, True))


def test_no_m5_relation_in_public(admin_conn: Connection) -> None:
    count = admin_conn.execute(
        text("SELECT count(*) FROM pg_tables WHERE schemaname = 'public' AND tablename = ANY(:t)"),
        {"t": list(M5_TABLES)},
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
        {"t": list(M5_TABLES)},
    ).all()
    assert {(r.tablename, r.policyname) for r in rows} == {
        (t, f"{t}_owner_isolation") for t in M5_TABLES
    }
    for r in rows:
        assert (r.permissive, r.roles, r.cmd, r.qual, r.with_check) == (
            "PERMISSIVE",
            ["fde_rls_user"],
            "ALL",
            POLICY_EXPR,
            POLICY_EXPR,
        )


@pytest.mark.parametrize("table", M5_TABLES)
def test_rls_user_privileges(admin_conn: Connection, table: str) -> None:
    # DELETE only on budgets: rules are deactivated and occurrences skipped/settled.
    assert _privileges(admin_conn, "fde_rls_user", table) == RLS_PRIVILEGES[table]


@pytest.mark.parametrize("role", NO_PRIVILEGE_ROLES)
def test_other_roles_have_no_table_privileges(admin_conn: Connection, role: str) -> None:
    for table in M5_TABLES:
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


def test_budget_foreign_keys(admin_conn: Connection) -> None:
    assert _foreign_keys(admin_conn, "budgets") == {
        "fk_budgets_user_id_user_profiles": (
            "FOREIGN KEY (user_id) REFERENCES app.user_profiles(user_id)",
            "a",
            [],
        ),
        "fk_budgets_user_id_category_id_categories": (
            "FOREIGN KEY (user_id, category_id) REFERENCES app.categories(user_id, id)",
            "a",
            [],
        ),
    }


def test_rule_foreign_keys_use_column_list_set_null(admin_conn: Connection) -> None:
    assert _foreign_keys(admin_conn, "recurring_rules") == {
        "fk_recurring_rules_user_id_user_profiles": (
            "FOREIGN KEY (user_id) REFERENCES app.user_profiles(user_id)",
            "a",
            [],
        ),
        "fk_recurring_rules_user_id_account_id_accounts": (
            "FOREIGN KEY (user_id, account_id) REFERENCES app.accounts(user_id, id)",
            "a",
            [],
        ),
        "fk_recurring_rules_user_id_category_id_categories": (
            "FOREIGN KEY (user_id, category_id) REFERENCES app.categories(user_id, id) "
            "ON DELETE SET NULL (category_id)",
            "n",
            ["category_id"],
        ),
    }


def test_occurrence_foreign_keys_use_column_list_set_null(admin_conn: Connection) -> None:
    assert _foreign_keys(admin_conn, "scheduled_occurrences") == {
        "fk_scheduled_occurrences_user_id_user_profiles": (
            "FOREIGN KEY (user_id) REFERENCES app.user_profiles(user_id)",
            "a",
            [],
        ),
        "fk_scheduled_occurrences_user_id_account_id_accounts": (
            "FOREIGN KEY (user_id, account_id) REFERENCES app.accounts(user_id, id)",
            "a",
            [],
        ),
        "fk_scheduled_occurrences_user_id_rule_id_recurring_rules": (
            "FOREIGN KEY (user_id, rule_id) REFERENCES app.recurring_rules(user_id, id) "
            "ON DELETE SET NULL (rule_id)",
            "n",
            ["rule_id"],
        ),
        "fk_scheduled_occurrences_user_id_category_id_categories": (
            "FOREIGN KEY (user_id, category_id) REFERENCES app.categories(user_id, id) "
            "ON DELETE SET NULL (category_id)",
            "n",
            ["category_id"],
        ),
        "fk_scheduled_occurrences_user_id_matched_txn_id_transactions": (
            "FOREIGN KEY (user_id, matched_transaction_id) "
            "REFERENCES app.transactions(user_id, id) "
            "ON DELETE SET NULL (matched_transaction_id)",
            "n",
            ["matched_transaction_id"],
        ),
    }


def test_occurrence_indexes(admin_conn: Connection) -> None:
    rows: dict[str, str] = dict(
        admin_conn.execute(
            text(
                "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'app' "
                "AND tablename = 'scheduled_occurrences' AND indexname LIKE ANY "
                "(ARRAY['ux_%', 'ix_%'])"
            )
        ).all()
    )
    assert rows == {
        "ux_scheduled_occurrences_user_id_rule_id_expected_date": (
            "CREATE UNIQUE INDEX ux_scheduled_occurrences_user_id_rule_id_expected_date "
            "ON app.scheduled_occurrences USING btree (user_id, rule_id, expected_date) "
            "WHERE (rule_id IS NOT NULL)"
        ),
        "ux_scheduled_occurrences_user_id_matched_transaction_id": (
            "CREATE UNIQUE INDEX ux_scheduled_occurrences_user_id_matched_transaction_id "
            "ON app.scheduled_occurrences USING btree (user_id, matched_transaction_id) "
            "WHERE (matched_transaction_id IS NOT NULL)"
        ),
        "ix_scheduled_occurrences_user_id_expected_date": (
            "CREATE INDEX ix_scheduled_occurrences_user_id_expected_date "
            "ON app.scheduled_occurrences USING btree (user_id, expected_date, id)"
        ),
    }


# --- RLS behaviour ---------------------------------------------------------------------------


def test_owner_writes_and_reads_only_own_rows(
    api_conn: Connection, owner: Owner, other: Owner
) -> None:
    with rls_tx(api_conn, owner.user_id):
        api_conn.execute(INSERT_RULE, rule_row(owner))
        api_conn.execute(INSERT_OCCURRENCE, occurrence_row(owner))
        api_conn.execute(
            INSERT_BUDGET,
            {
                "user_id": owner.user_id,
                "category_id": owner.category,
                "month_start": "2026-03-01",
                "limit_inr": "1000.00",
            },
        )
    for table in M5_TABLES:
        with rls_tx(api_conn, owner.user_id):
            mine = api_conn.execute(text(f"SELECT count(*) FROM app.{table}")).scalar_one()  # noqa: S608
        with rls_tx(api_conn, other.user_id):
            theirs = api_conn.execute(text(f"SELECT count(*) FROM app.{table}")).scalar_one()  # noqa: S608
        with rls_tx(api_conn, None):
            nobody = api_conn.execute(text(f"SELECT count(*) FROM app.{table}")).scalar_one()  # noqa: S608
        assert (mine, theirs, nobody) == (1, 0, 0), table


def test_writes_for_another_user_are_rejected_by_with_check(
    api_conn: Connection, owner: Owner, other: Owner
) -> None:
    expect_violation(api_conn, other.user_id, INSUFFICIENT_PRIVILEGE, INSERT_RULE, rule_row(owner))
    expect_violation(
        api_conn, None, INSUFFICIENT_PRIVILEGE, INSERT_OCCURRENCE, occurrence_row(owner)
    )


def test_composite_fks_block_cross_tenant_references(
    api_conn: Connection, owner: Owner, other: Owner
) -> None:
    # owner's row pointing at other's account / category / transaction.
    expect_violation(
        api_conn,
        owner.user_id,
        FOREIGN_KEY_VIOLATION,
        INSERT_RULE,
        rule_row(owner, account_id=other.account),
    )
    expect_violation(
        api_conn,
        owner.user_id,
        FOREIGN_KEY_VIOLATION,
        INSERT_OCCURRENCE,
        occurrence_row(owner, category_id=other.category),
    )
    expect_violation(
        api_conn,
        owner.user_id,
        FOREIGN_KEY_VIOLATION,
        INSERT_OCCURRENCE,
        settled_with_txn(owner, matched_transaction_id=other.transaction),
    )


@pytest.mark.parametrize("table", ["recurring_rules", "scheduled_occurrences"])
def test_rls_user_cannot_delete_rules_or_occurrences(
    api_conn: Connection, owner: Owner, table: str
) -> None:
    expect_violation(
        api_conn,
        owner.user_id,
        INSUFFICIENT_PRIVILEGE,
        text(f"DELETE FROM app.{table}"),  # noqa: S608  # fixed names
        {},
    )


def test_rls_user_can_delete_own_budget(api_conn: Connection, owner: Owner, other: Owner) -> None:
    values = {
        "user_id": owner.user_id,
        "category_id": owner.category,
        "month_start": "2026-03-01",
        "limit_inr": "1000.00",
    }
    with rls_tx(api_conn, owner.user_id):
        api_conn.execute(INSERT_BUDGET, values)
    with rls_tx(api_conn, other.user_id):
        assert api_conn.execute(text("DELETE FROM app.budgets")).rowcount == 0
    with rls_tx(api_conn, owner.user_id):
        assert api_conn.execute(text("DELETE FROM app.budgets")).rowcount == 1


# --- CHECK constraints -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("month_start", "limit_inr"),
    [("2026-03-02", "1000.00"), ("2026-03-01", "0.00"), ("2026-03-01", "-5.00")],
)
def test_budget_checks(
    api_conn: Connection, owner: Owner, month_start: str, limit_inr: str
) -> None:
    expect_violation(
        api_conn,
        owner.user_id,
        CHECK_VIOLATION,
        INSERT_BUDGET,
        {
            "user_id": owner.user_id,
            "category_id": owner.category,
            "month_start": month_start,
            "limit_inr": limit_inr,
        },
    )


def test_budget_is_unique_per_category_and_month(api_conn: Connection, owner: Owner) -> None:
    values = {
        "user_id": owner.user_id,
        "category_id": owner.category,
        "month_start": "2026-03-01",
        "limit_inr": "1000.00",
    }
    with rls_tx(api_conn, owner.user_id):
        api_conn.execute(INSERT_BUDGET, values)
    expect_violation(api_conn, owner.user_id, UNIQUE_VIOLATION, INSERT_BUDGET, values)


@pytest.mark.parametrize(
    "overrides",
    [
        {"rule_type": "INCOME", "certainty": None},
        {"rule_type": "INCOME", "certainty": "MAYBE"},
        {"rule_type": "EXPENSE", "certainty": "CONFIRMED"},
        {"rule_type": "REFUND"},
        {"cadence": "DAILY"},
        {"amount_inr": "0.00"},
        {"anchor_date": "2026-03-01", "end_date": "2026-02-28"},
    ],
)
def test_rule_checks(api_conn: Connection, owner: Owner, overrides: dict[str, Any]) -> None:
    expect_violation(
        api_conn, owner.user_id, CHECK_VIOLATION, INSERT_RULE, rule_row(owner, **overrides)
    )


@pytest.mark.parametrize("certainty", ["CONFIRMED", "ESTIMATED"])
def test_income_rule_accepts_certainty(api_conn: Connection, owner: Owner, certainty: str) -> None:
    with rls_tx(api_conn, owner.user_id):
        api_conn.execute(
            INSERT_RULE, rule_row(owner, rule_type="INCOME", certainty=certainty, title="Salary")
        )


def _valid_occurrences(owner: Owner) -> list[dict[str, Any]]:
    return [
        occurrence_row(owner),
        occurrence_row(owner, status="SKIPPED"),
        settled_with_txn(owner),
        settled_manual(owner),
        occurrence_row(owner, occurrence_type="INCOME", certainty="ESTIMATED"),
    ]


def test_valid_status_combinations(api_conn: Connection, owner: Owner) -> None:
    with rls_tx(api_conn, owner.user_id):
        for row in _valid_occurrences(owner):
            api_conn.execute(INSERT_OCCURRENCE, row)


@pytest.mark.parametrize(
    "case",
    [
        "pending_with_settled_date",
        "pending_with_txn",
        "skipped_with_timezone",
        "skipped_with_settled_at",
        "with_txn_missing_txn",
        "with_txn_missing_settled_at",
        "with_txn_zero_amount",
        "manual_with_txn",
        "manual_missing_timezone",
        "manual_missing_amount",
        "manual_negative_amount",
        "unknown_status",
        "income_without_certainty",
        "expense_with_certainty",
        "zero_expected_amount",
    ],
)
def test_status_coupling_and_occurrence_checks(
    api_conn: Connection, owner: Owner, case: str
) -> None:
    rows: dict[str, dict[str, Any]] = {
        "pending_with_settled_date": occurrence_row(owner, settled_date="2026-03-01"),
        "pending_with_txn": occurrence_row(owner, matched_transaction_id=owner.transaction),
        "skipped_with_timezone": occurrence_row(
            owner, status="SKIPPED", settlement_timezone="Asia/Kolkata"
        ),
        "skipped_with_settled_at": occurrence_row(
            owner, status="SKIPPED", settled_at="2026-03-01T00:00:00Z"
        ),
        "with_txn_missing_txn": settled_with_txn(owner) | {"matched_transaction_id": None},
        "with_txn_missing_settled_at": settled_with_txn(owner) | {"settled_at": None},
        "with_txn_zero_amount": settled_with_txn(owner) | {"settled_amount_inr": "0.00"},
        "manual_with_txn": settled_manual(owner) | {"matched_transaction_id": owner.transaction},
        "manual_missing_timezone": settled_manual(owner) | {"settlement_timezone": None},
        "manual_missing_amount": settled_manual(owner) | {"settled_amount_inr": None},
        "manual_negative_amount": settled_manual(owner) | {"settled_amount_inr": "-1.00"},
        "unknown_status": occurrence_row(owner, status="DONE"),
        "income_without_certainty": occurrence_row(owner, occurrence_type="INCOME"),
        "expense_with_certainty": occurrence_row(owner, certainty="CONFIRMED"),
        "zero_expected_amount": occurrence_row(owner, expected_amount_inr="0.00"),
    }
    expect_violation(api_conn, owner.user_id, CHECK_VIOLATION, INSERT_OCCURRENCE, rows[case])


def test_rule_date_and_matched_transaction_are_unique(api_conn: Connection, owner: Owner) -> None:
    rule = rule_row(owner)
    with rls_tx(api_conn, owner.user_id):
        api_conn.execute(INSERT_RULE, rule)
        api_conn.execute(INSERT_OCCURRENCE, occurrence_row(owner, rule_id=rule["id"]))
        api_conn.execute(INSERT_OCCURRENCE, settled_with_txn(owner))
        # One-off occurrences (rule_id NULL) may share a date.
        api_conn.execute(INSERT_OCCURRENCE, occurrence_row(owner))
        api_conn.execute(INSERT_OCCURRENCE, occurrence_row(owner))
    expect_violation(
        api_conn,
        owner.user_id,
        UNIQUE_VIOLATION,
        INSERT_OCCURRENCE,
        occurrence_row(owner, rule_id=rule["id"]),
    )
    expect_violation(
        api_conn, owner.user_id, UNIQUE_VIOLATION, INSERT_OCCURRENCE, settled_with_txn(owner)
    )


# --- ON DELETE SET NULL (column list) --------------------------------------------------------


def test_deleting_parents_clears_only_the_listed_column(
    admin_conn: Connection, owner: Owner
) -> None:
    rule = rule_row(owner, category_id=owner.category)
    occurrence = occurrence_row(owner, rule_id=rule["id"], category_id=owner.category)
    admin_insert(admin_conn, INSERT_RULE, rule)
    admin_insert(admin_conn, INSERT_OCCURRENCE, occurrence)

    admin_conn.execute(text("DELETE FROM app.categories WHERE id = :id"), {"id": owner.category})
    admin_conn.execute(text("DELETE FROM app.recurring_rules WHERE id = :id"), {"id": rule["id"]})
    admin_conn.commit()

    row = admin_conn.execute(
        text("SELECT user_id, rule_id, category_id FROM app.scheduled_occurrences WHERE id = :id"),
        {"id": occurrence["id"]},
    ).one()
    admin_conn.rollback()
    assert (str(row.user_id), row.rule_id, row.category_id) == (owner.user_id, None, None)


def test_deleting_a_matched_transaction_is_blocked_by_status_coupling(
    admin_conn: Connection, owner: Owner
) -> None:
    # SET NULL (matched_transaction_id) would leave a SETTLED_WITH_TXN row
    # without its transaction, which ck_scheduled_occurrences_status_fields forbids.
    admin_insert(admin_conn, INSERT_OCCURRENCE, settled_with_txn(owner))
    with pytest.raises(DBAPIError) as exc:
        admin_conn.execute(
            text("DELETE FROM app.transactions WHERE id = :id"), {"id": owner.transaction}
        )
    admin_conn.rollback()
    assert sqlstate(exc) == CHECK_VIOLATION
    assert "ck_scheduled_occurrences_status_fields" in str(exc.value.orig)


def test_m5_constraint_names_fit_the_identifier_limit(admin_conn: Connection) -> None:
    names = admin_conn.execute(
        text(
            "SELECT conname FROM pg_constraint WHERE conrelid = ANY(ARRAY["
            "'app.budgets'::regclass, 'app.recurring_rules'::regclass, "
            "'app.scheduled_occurrences'::regclass])"
        )
    ).scalars()
    # Truncated names would end exactly at 63 bytes; every M5 name is shorter.
    assert all(len(name) < 63 for name in names)
