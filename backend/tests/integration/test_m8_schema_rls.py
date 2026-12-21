"""Milestone 8 in PostgreSQL 16: ``app.purchase_scenarios`` ownership, privileges, RLS, CHECKs.

Behavioural checks connect as the runtime login role (``fde_api_role``) and
switch with ``SET LOCAL ROLE fde_rls_user`` exactly like the API does; seeding
runs as the bootstrap superuser.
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
    rls_tx,
    sqlstate,
)

pytestmark = pytest.mark.usefixtures("clean_profiles")

TABLE = "purchase_scenarios"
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
RLS_VIOLATION = "42501"

INSERT_SCENARIO = text(
    "INSERT INTO app.purchase_scenarios (id, user_id, title, purchase_amount_inr, target_date, "
    "horizon_days, income_certainty, emi_mode, down_payment_inr, tenure_months, "
    "annual_interest_rate_pct, processing_fee_inr, apply_gst_on_interest, notes, is_archived) "
    "VALUES (:id, :user_id, :title, :purchase_amount_inr, :target_date, :horizon_days, "
    ":income_certainty, :emi_mode, :down_payment_inr, :tenure_months, "
    ":annual_interest_rate_pct, :processing_fee_inr, :apply_gst_on_interest, :notes, "
    ":is_archived)"
)


def new_user(admin_conn: Connection) -> str:
    user_id = str(uuid.uuid4())
    admin_conn.execute(text("INSERT INTO app.user_profiles (user_id) VALUES (:u)"), {"u": user_id})
    admin_conn.commit()
    return user_id


@pytest.fixture
def owner(admin_conn: Connection) -> str:
    return new_user(admin_conn)


@pytest.fixture
def other(admin_conn: Connection) -> str:
    return new_user(admin_conn)


def cash_row(user_id: str, **overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "id": str(uuid.uuid4()),
        "user_id": user_id,
        "title": "Laptop",
        "purchase_amount_inr": "60000.00",
        "target_date": "2026-03-20",
        "horizon_days": 30,
        "income_certainty": "CONFIRMED_ONLY",
        "emi_mode": None,
        "down_payment_inr": "0.00",
        "tenure_months": None,
        "annual_interest_rate_pct": None,
        "processing_fee_inr": "0.00",
        "apply_gst_on_interest": False,
        "notes": None,
        "is_archived": False,
    }
    values.update(overrides)
    return values


def emi_row(user_id: str, **overrides: Any) -> dict[str, Any]:
    emi = {
        "emi_mode": "REDUCING_BALANCE",
        "down_payment_inr": "10000.00",
        "tenure_months": 12,
        "annual_interest_rate_pct": "15.500",
        "processing_fee_inr": "499.00",
        "apply_gst_on_interest": True,
    }
    return cash_row(user_id, **(emi | overrides))


def expect_violation(
    conn: Connection, user_id: str | None, code: str, statement: Any, values: Any
) -> pytest.ExceptionInfo[DBAPIError]:
    with pytest.raises(DBAPIError) as exc, rls_tx(conn, user_id):
        conn.execute(statement, values)
    assert sqlstate(exc) == code, exc.value
    return exc


def _privileges(admin_conn: Connection, role: str) -> set[str]:
    return {
        privilege
        for privilege in ALL_PRIVILEGES
        if admin_conn.execute(
            text("SELECT has_table_privilege(:r, :t, :p)"),
            {"r": role, "t": f"app.{TABLE}", "p": privilege},
        ).scalar_one()
    }


# --- catalog ---------------------------------------------------------------------------------


def test_table_owned_by_migrator_with_forced_rls(admin_conn: Connection) -> None:
    row = admin_conn.execute(
        text(
            "SELECT pg_get_userbyid(c.relowner) AS owner, c.relrowsecurity, "
            "c.relforcerowsecurity FROM pg_class c JOIN pg_namespace n "
            "ON n.oid = c.relnamespace WHERE n.nspname = 'app' AND c.relname = :t"
        ),
        {"t": TABLE},
    ).one()
    assert tuple(row) == ("fde_migrator", True, True)


def test_policy_is_fail_closed(admin_conn: Connection) -> None:
    rows = admin_conn.execute(
        text(
            "SELECT policyname, permissive, roles::text[] AS roles, cmd, qual, with_check "
            "FROM pg_policies WHERE schemaname = 'app' AND tablename = :t"
            # The purge executor's policies (Milestone 11) are checked in test_m11_schema_rls.py.
            " AND policyname NOT LIKE '%\\_deletion\\_executor'"
        ),
        {"t": TABLE},
    ).all()
    assert [tuple(r) for r in rows] == [
        (
            "purchase_scenarios_owner_isolation",
            "PERMISSIVE",
            ["fde_rls_user"],
            "ALL",
            POLICY_EXPR,
            POLICY_EXPR,
        )
    ]


def test_rls_user_has_select_insert_update_and_no_delete(admin_conn: Connection) -> None:
    assert _privileges(admin_conn, "fde_rls_user") == {"SELECT", "INSERT", "UPDATE"}


@pytest.mark.parametrize("role", NO_PRIVILEGE_ROLES)
def test_other_roles_have_no_table_privileges(admin_conn: Connection, role: str) -> None:
    acl = admin_conn.execute(
        text(
            "SELECT coalesce(array_agg(a.privilege_type), '{}') FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace, "
            "aclexplode(coalesce(c.relacl, acldefault('r', c.relowner))) a "
            "WHERE n.nspname = 'app' AND c.relname = :t AND a.grantee = "
            "CASE WHEN :r = 'public' THEN 0 ELSE (SELECT oid FROM pg_roles WHERE rolname = :r) "
            "END"
        ),
        {"t": TABLE, "r": role},
    ).scalar_one()
    assert acl == [], role


def test_keys_and_index(admin_conn: Connection) -> None:
    constraints: dict[str, str] = dict(
        admin_conn.execute(
            text(
                "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conrelid = 'app.purchase_scenarios'::regclass AND contype <> 'c'"
            )
        ).all()
    )
    assert constraints == {
        "pk_purchase_scenarios": "PRIMARY KEY (id)",
        "uq_purchase_scenarios_user_id_id": "UNIQUE (user_id, id)",
        # The brief's DDL names user_profiles(id); the profile key column is user_id.
        "fk_purchase_scenarios_user_id_user_profiles": (
            "FOREIGN KEY (user_id) REFERENCES app.user_profiles(user_id)"
        ),
    }
    indexes: dict[str, str] = dict(
        admin_conn.execute(
            text(
                "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'app' "
                "AND tablename = :t AND indexname LIKE 'ix_%'"
            ),
            {"t": TABLE},
        ).all()
    )
    assert indexes == {
        "ix_purchase_scenarios_user_id_created_at": (
            "CREATE INDEX ix_purchase_scenarios_user_id_created_at ON app.purchase_scenarios "
            "USING btree (user_id, created_at DESC, id DESC)"
        )
    }


def test_columns_types_nullability_and_defaults(admin_conn: Connection) -> None:
    rows = admin_conn.execute(
        text(
            "SELECT column_name, data_type, character_maximum_length, numeric_precision, "
            "numeric_scale, is_nullable, column_default FROM information_schema.columns "
            "WHERE table_schema = 'app' AND table_name = :t ORDER BY ordinal_position"
        ),
        {"t": TABLE},
    ).all()
    assert [tuple(r) for r in rows] == [
        ("id", "uuid", None, None, None, "NO", "gen_random_uuid()"),
        ("user_id", "uuid", None, None, None, "NO", None),
        ("title", "character varying", 160, None, None, "NO", None),
        ("purchase_amount_inr", "numeric", None, 14, 2, "NO", None),
        ("target_date", "date", None, None, None, "NO", None),
        ("horizon_days", "integer", None, 32, 0, "NO", "30"),
        (
            "income_certainty",
            "character varying",
            24,
            None,
            None,
            "NO",
            "'CONFIRMED_ONLY'::character varying",
        ),
        ("emi_mode", "character varying", 24, None, None, "YES", None),
        ("down_payment_inr", "numeric", None, 14, 2, "NO", "0.00"),
        ("tenure_months", "integer", None, 32, 0, "YES", None),
        ("annual_interest_rate_pct", "numeric", None, 6, 3, "YES", None),
        ("processing_fee_inr", "numeric", None, 14, 2, "NO", "0.00"),
        ("apply_gst_on_interest", "boolean", None, None, None, "NO", "false"),
        ("notes", "text", None, None, None, "YES", None),
        ("is_archived", "boolean", None, None, None, "NO", "false"),
        ("created_at", "timestamp with time zone", None, None, None, "NO", "now()"),
        ("updated_at", "timestamp with time zone", None, None, None, "NO", "now()"),
    ]


def test_check_definitions(admin_conn: Connection) -> None:
    rows: dict[str, str] = dict(
        admin_conn.execute(
            text(
                "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conrelid = 'app.purchase_scenarios'::regclass AND contype = 'c'"
            )
        ).all()
    )
    assert rows == {
        "ck_purchase_scenarios_title_not_blank": "CHECK ((btrim((title)::text) <> ''::text))",
        "ck_purchase_scenarios_purchase_amount_inr_positive": (
            "CHECK ((purchase_amount_inr > (0)::numeric))"
        ),
        "ck_purchase_scenarios_horizon_days_range": (
            "CHECK (((horizon_days >= 1) AND (horizon_days <= 365)))"
        ),
        "ck_purchase_scenarios_income_certainty": (
            "CHECK (((income_certainty)::text = ANY ((ARRAY['CONFIRMED_ONLY'::character varying, "
            "'INCLUDE_ESTIMATED'::character varying])::text[])))"
        ),
        "ck_purchase_scenarios_emi_mode": (
            "CHECK (((emi_mode)::text = ANY ((ARRAY['REDUCING_BALANCE'::character varying, "
            "'FLAT_RATE'::character varying, 'NO_COST_EMI'::character varying])::text[])))"
        ),
        "ck_purchase_scenarios_down_payment_inr_range": (
            "CHECK (((down_payment_inr >= (0)::numeric) "
            "AND (down_payment_inr < purchase_amount_inr)))"
        ),
        "ck_purchase_scenarios_tenure_months_range": (
            "CHECK (((tenure_months >= 1) AND (tenure_months <= 120)))"
        ),
        "ck_purchase_scenarios_annual_interest_rate_pct_range": (
            "CHECK (((annual_interest_rate_pct >= (0)::numeric) "
            "AND (annual_interest_rate_pct <= (100)::numeric)))"
        ),
        "ck_purchase_scenarios_processing_fee_inr_non_negative": (
            "CHECK ((processing_fee_inr >= (0)::numeric))"
        ),
        "ck_purchase_scenarios_emi_terms": (
            "CHECK ((((emi_mode IS NULL) AND (tenure_months IS NULL) "
            "AND (annual_interest_rate_pct IS NULL)) OR ((emi_mode IS NOT NULL) "
            "AND (tenure_months IS NOT NULL) AND (annual_interest_rate_pct IS NOT NULL))))"
        ),
        "ck_purchase_scenarios_cash_only_defaults": (
            "CHECK (((emi_mode IS NOT NULL) OR ((down_payment_inr = (0)::numeric) "
            "AND (processing_fee_inr = (0)::numeric) AND (NOT apply_gst_on_interest))))"
        ),
    }


def test_constraint_names_fit_the_identifier_limit(admin_conn: Connection) -> None:
    names = list(
        admin_conn.execute(
            text(
                "SELECT conname FROM pg_constraint "
                "WHERE conrelid = 'app.purchase_scenarios'::regclass "
                "UNION ALL SELECT indexname FROM pg_indexes WHERE schemaname = 'app' "
                "AND tablename = 'purchase_scenarios'"
            )
        ).scalars()
    )
    assert len(names) == 14 + 3  # 14 constraints, 3 indexes (pk, uq, ix)
    # A truncated name would end exactly at 63 bytes; every M8 name is shorter.
    assert all(len(name.encode()) < 63 for name in names)


# --- RLS behaviour ---------------------------------------------------------------------------


def test_owner_writes_and_reads_only_own_rows(api_conn: Connection, owner: str, other: str) -> None:
    with rls_tx(api_conn, owner):
        api_conn.execute(INSERT_SCENARIO, cash_row(owner))
        api_conn.execute(INSERT_SCENARIO, emi_row(owner))
    with rls_tx(api_conn, other):
        api_conn.execute(INSERT_SCENARIO, cash_row(other))
    with rls_tx(api_conn, owner):
        users = list(api_conn.execute(text("SELECT user_id::text FROM app.purchase_scenarios")))
    assert [u for (u,) in users] == [owner, owner]
    with rls_tx(api_conn, None):  # no user bound: the predicate is NULL, nothing is visible
        count = api_conn.execute(text("SELECT count(*) FROM app.purchase_scenarios")).scalar_one()
    assert count == 0


def test_writes_for_another_user_are_rejected_by_with_check(
    api_conn: Connection, owner: str, other: str
) -> None:
    expect_violation(api_conn, owner, RLS_VIOLATION, INSERT_SCENARIO, cash_row(other))
    expect_violation(api_conn, None, RLS_VIOLATION, INSERT_SCENARIO, cash_row(owner))


def test_updates_cannot_move_a_scenario_to_another_user(
    api_conn: Connection, owner: str, other: str
) -> None:
    row = cash_row(owner)
    with rls_tx(api_conn, owner):
        api_conn.execute(INSERT_SCENARIO, row)
    expect_violation(
        api_conn,
        owner,
        RLS_VIOLATION,
        text("UPDATE app.purchase_scenarios SET user_id = :u WHERE id = :id"),
        {"u": other, "id": row["id"]},
    )
    # Another user's UPDATE matches nothing (the row is invisible to them).
    with rls_tx(api_conn, other):
        updated = api_conn.execute(
            text("UPDATE app.purchase_scenarios SET is_archived = true WHERE id = :id"),
            {"id": row["id"]},
        ).rowcount
    assert updated == 0


def test_rls_user_cannot_delete(api_conn: Connection, owner: str) -> None:
    with rls_tx(api_conn, owner):
        api_conn.execute(INSERT_SCENARIO, cash_row(owner))
    expect_violation(
        api_conn, owner, INSUFFICIENT_PRIVILEGE, text("DELETE FROM app.purchase_scenarios"), {}
    )


def test_a_scenario_needs_an_existing_profile(api_conn: Connection) -> None:
    stranger = str(uuid.uuid4())  # passes WITH CHECK, fails the profile FK
    expect_violation(api_conn, stranger, FOREIGN_KEY_VIOLATION, INSERT_SCENARIO, cash_row(stranger))


# --- CHECK constraints -----------------------------------------------------------------------


def test_valid_cash_and_emi_rows_and_defaults(api_conn: Connection, owner: str) -> None:
    with rls_tx(api_conn, owner):
        api_conn.execute(INSERT_SCENARIO, cash_row(owner))
        api_conn.execute(INSERT_SCENARIO, emi_row(owner, annual_interest_rate_pct="0.000"))
        api_conn.execute(INSERT_SCENARIO, emi_row(owner, emi_mode="NO_COST_EMI"))
        api_conn.execute(
            INSERT_SCENARIO,
            emi_row(
                owner,
                emi_mode="FLAT_RATE",
                tenure_months=120,
                annual_interest_rate_pct="100.000",
                down_payment_inr="59999.99",
            ),
        )
        defaults = api_conn.execute(
            text(
                "INSERT INTO app.purchase_scenarios (user_id, title, purchase_amount_inr, "
                "target_date) VALUES (:u, 'Phone', '25000.00', '2026-04-01') RETURNING "
                "horizon_days, income_certainty, emi_mode, down_payment_inr::text, "
                "tenure_months, annual_interest_rate_pct, processing_fee_inr::text, "
                "apply_gst_on_interest, notes, is_archived"
            ),
            {"u": owner},
        ).one()
    assert tuple(defaults) == (
        30,
        "CONFIRMED_ONLY",
        None,
        "0.00",
        None,
        None,
        "0.00",
        False,
        None,
        False,
    )


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"title": "   "}, "ck_purchase_scenarios_title_not_blank"),
        ({"horizon_days": 0}, "ck_purchase_scenarios_horizon_days_range"),
        ({"horizon_days": 366}, "ck_purchase_scenarios_horizon_days_range"),
        ({"income_certainty": "MAYBE"}, "ck_purchase_scenarios_income_certainty"),
        ({"emi_mode": "BALLOON"}, "ck_purchase_scenarios_emi_mode"),
        ({"down_payment_inr": "-0.01"}, "ck_purchase_scenarios_down_payment_inr_range"),
        ({"down_payment_inr": "60000.00"}, "ck_purchase_scenarios_down_payment_inr_range"),
        ({"tenure_months": 0}, "ck_purchase_scenarios_tenure_months_range"),
        ({"tenure_months": 121}, "ck_purchase_scenarios_tenure_months_range"),
        (
            {"annual_interest_rate_pct": "-0.001"},
            "ck_purchase_scenarios_annual_interest_rate_pct_range",
        ),
        (
            {"annual_interest_rate_pct": "100.001"},
            "ck_purchase_scenarios_annual_interest_rate_pct_range",
        ),
        ({"processing_fee_inr": "-1.00"}, "ck_purchase_scenarios_processing_fee_inr_non_negative"),
        ({"tenure_months": None}, "ck_purchase_scenarios_emi_terms"),
        ({"annual_interest_rate_pct": None}, "ck_purchase_scenarios_emi_terms"),
        (
            {
                "emi_mode": None,
                "down_payment_inr": "0.00",
                "processing_fee_inr": "0.00",
                "apply_gst_on_interest": False,
            },
            "ck_purchase_scenarios_emi_terms",
        ),
    ],
)
def test_emi_row_checks(
    api_conn: Connection, owner: str, overrides: dict[str, Any], constraint: str
) -> None:
    # PostgreSQL tests CHECKs in name order. A purchase amount <= 0 always breaks
    # ck_..._down_payment_inr_range first (down >= 0 is not below it), so
    # ck_..._purchase_amount_inr_positive is covered by test_check_definitions and below.
    exc = expect_violation(
        api_conn, owner, CHECK_VIOLATION, INSERT_SCENARIO, emi_row(owner, **overrides)
    )
    assert constraint in str(exc.value.orig)


@pytest.mark.parametrize("amount", ["0.00", "-1.00"])
def test_a_purchase_amount_must_be_positive(api_conn: Connection, owner: str, amount: str) -> None:
    exc = expect_violation(
        api_conn,
        owner,
        CHECK_VIOLATION,
        INSERT_SCENARIO,
        cash_row(owner, purchase_amount_inr=amount),
    )
    message = str(exc.value.orig)
    assert (
        "ck_purchase_scenarios_down_payment_inr_range" in message
        or "ck_purchase_scenarios_purchase_amount_inr_positive" in message
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"down_payment_inr": "1.00"},
        {"processing_fee_inr": "1.00"},
        {"apply_gst_on_interest": True},
    ],
)
def test_a_cash_only_scenario_keeps_the_emi_columns_at_their_defaults(
    api_conn: Connection, owner: str, overrides: dict[str, Any]
) -> None:
    exc = expect_violation(
        api_conn, owner, CHECK_VIOLATION, INSERT_SCENARIO, cash_row(owner, **overrides)
    )
    assert "ck_purchase_scenarios_cash_only_defaults" in str(exc.value.orig)
