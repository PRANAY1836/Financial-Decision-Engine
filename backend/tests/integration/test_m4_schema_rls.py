"""Milestone 4 in PostgreSQL 16: provisioning, privileges, RLS, composite FKs, deferred validator.

Behavioural checks connect as the runtime login role (``fde_api_role``) and
switch with ``SET LOCAL ROLE fde_rls_user`` exactly like the API does. The
transfer validator runs at COMMIT (``DEFERRABLE INITIALLY DEFERRED``), so every
broken transfer below is written successfully and then rejected by the commit
with SQLSTATE FDE02, leaving nothing behind.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from tests.integration.helpers import (
    CHECK_VIOLATION,
    FOREIGN_KEY_VIOLATION,
    INSERT_SNAPSHOT,
    INSUFFICIENT_PRIVILEGE,
    admin_seed_account,
    rls_tx,
    snapshot_values,
    sqlstate,
)

pytestmark = pytest.mark.usefixtures("clean_profiles")

TRANSFER_INTEGRITY_VIOLATION = "FDE02"
UNIQUE_VIOLATION = "23505"
M4_TABLES = ("transfers", "transactions", "snapshot_transaction_decisions")
VALIDATED_TABLES = ("transfers", "transactions")
VALIDATOR = "fde_integrity_validator"
POLICY_EXPR = (
    "(user_id = (NULLIF(current_setting('app.current_user_id'::text, true), ''::text))::uuid)"
)
ALL_PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER")
NO_PRIVILEGE_ROLES = (
    "fde_api_role",
    "fde_deletion_worker",
    "fde_deletion_operator",
    # fde_deletion_executor: SELECT, DELETE since Milestone 11 (test_m11_schema_rls.py).
    "anon",
    "authenticated",
    "public",
)

INSERT_TRANSFER = text(
    "INSERT INTO app.transfers (id, user_id, from_account_id, to_account_id, amount_inr, "
    "transfer_date) VALUES (:id, :user_id, :from_account_id, :to_account_id, :amount_inr, "
    ":transfer_date)"
)
INSERT_TRANSACTION = text(
    "INSERT INTO app.transactions (id, user_id, account_id, category_id, transfer_id, txn_type, "
    "direction, amount_inr, txn_date, merchant_or_title) VALUES (:id, :user_id, :account_id, "
    ":category_id, :transfer_id, :txn_type, :direction, :amount_inr, :txn_date, :title)"
)
INSERT_DECISION = text(
    "INSERT INTO app.snapshot_transaction_decisions (user_id, account_id, snapshot_id, "
    "transaction_id, decision) VALUES (:user_id, :account_id, :snapshot_id, :transaction_id, "
    "'INCLUDED_IN_SNAPSHOT')"
)


# --- fixtures and builders -----------------------------------------------------------------


class Owner:
    """One user with two active accounts (A and B), seeded as the superuser."""

    def __init__(self, admin_conn: Connection) -> None:
        self.user_id = str(uuid.uuid4())
        self.account_a = admin_seed_account(admin_conn, self.user_id, "Account A")
        self.account_b = admin_seed_account(admin_conn, self.user_id, "Account B")


@pytest.fixture
def owner(admin_conn: Connection) -> Owner:
    return Owner(admin_conn)


def transfer_row(owner: Owner, **overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "id": str(uuid.uuid4()),
        "user_id": owner.user_id,
        "from_account_id": owner.account_a,
        "to_account_id": owner.account_b,
        "amount_inr": "250.00",
        "transfer_date": "2026-03-01",
    }
    values.update(overrides)
    return values


def leg(transfer: dict[str, Any], txn_type: str, **overrides: Any) -> dict[str, Any]:
    out = txn_type == "TRANSFER_OUT"
    values: dict[str, Any] = {
        "id": str(uuid.uuid4()),
        "user_id": transfer["user_id"],
        "account_id": transfer["from_account_id"] if out else transfer["to_account_id"],
        "category_id": None,
        "transfer_id": transfer["id"],
        "txn_type": txn_type,
        "direction": "DEBIT" if out else "CREDIT",
        "amount_inr": transfer["amount_inr"],
        "txn_date": transfer["transfer_date"],
        "title": "Transfer",
    }
    values.update(overrides)
    return values


def expense_row(owner: Owner, account_id: str, **overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "id": str(uuid.uuid4()),
        "user_id": owner.user_id,
        "account_id": account_id,
        "category_id": None,
        "transfer_id": None,
        "txn_type": "EXPENSE",
        "direction": "DEBIT",
        "amount_inr": "99.50",
        "txn_date": "2026-03-02",
        "title": "Groceries",
    }
    values.update(overrides)
    return values


def write_valid_transfer(api_conn: Connection, owner: Owner) -> dict[str, Any]:
    transfer = transfer_row(owner)
    with rls_tx(api_conn, owner.user_id):
        api_conn.execute(INSERT_TRANSFER, transfer)
        api_conn.execute(INSERT_TRANSACTION, leg(transfer, "TRANSFER_OUT"))
        api_conn.execute(INSERT_TRANSACTION, leg(transfer, "TRANSFER_IN"))
    return transfer


def count_rows(admin_conn: Connection, table: str, user_id: str) -> int:
    admin_conn.rollback()
    count = admin_conn.execute(
        text(f"SELECT count(*) FROM app.{table} WHERE user_id = :u"),  # noqa: S608  # fixed names
        {"u": user_id},
    ).scalar_one()
    admin_conn.rollback()
    assert isinstance(count, int)
    return count


@contextmanager
def fails_at_commit(conn: Connection, user_id: str) -> Iterator[Connection]:
    """Every write in the block must succeed; the COMMIT must then fail with FDE02."""
    writes_accepted = False
    # The whole transaction runs inside pytest.raises: the error comes from its COMMIT.
    with pytest.raises(DBAPIError) as exc, rls_tx(conn, user_id):  # noqa: PT012
        yield conn
        writes_accepted = True  # reached only if no statement failed
    assert writes_accepted, "a write failed before COMMIT; the check must be deferred"
    assert sqlstate(exc) == TRANSFER_INTEGRITY_VIOLATION
    assert "TRANSFER_INTEGRITY_VIOLATION" in str(exc.value.orig)


# --- provisioning (v1.3.1 Section 1.2) ---------------------------------------------------


def test_validator_function_is_owned_hardened_and_not_public(admin_conn: Connection) -> None:
    row = admin_conn.execute(
        text(
            "SELECT pg_get_userbyid(p.proowner) AS owner, p.prosecdef, p.proconfig, "
            "p.prorettype::regtype::text AS returns, l.lanname, "
            "has_function_privilege('public', p.oid, 'EXECUTE') AS public_execute, "
            "ARRAY(SELECT DISTINCT a.grantee::regrole::text FROM "
            "aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a ORDER BY 1) AS grantees "
            "FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
            "JOIN pg_language l ON l.oid = p.prolang "
            "WHERE n.nspname = 'app' AND p.proname = 'trg_verify_transfer_balance'"
        )
    ).one()
    assert row.owner == VALIDATOR
    assert row.prosecdef is True
    assert row.proconfig == ['search_path=""']
    assert (row.returns, row.lanname) == ("trigger", "plpgsql")
    assert row.public_execute is False
    # Only the owner holds EXECUTE: no PUBLIC entry (grantee 0), no migrator, no runtime role.
    assert row.grantees == [VALIDATOR]
    for role in ("fde_migrator", "fde_rls_user", "fde_api_role"):
        assert (
            admin_conn.execute(
                text(
                    "SELECT has_function_privilege(:r, 'app.trg_verify_transfer_balance()', "
                    "'EXECUTE')"
                ),
                {"r": role},
            ).scalar_one()
            is False
        ), role


def test_migrator_keeps_no_validator_membership_and_validator_cannot_create(
    admin_conn: Connection,
) -> None:
    memberships = admin_conn.execute(
        text(
            "SELECT count(*) FROM pg_auth_members WHERE roleid = CAST(:v AS regrole) "
            "AND member = 'fde_migrator'::regrole"
        ),
        {"v": VALIDATOR},
    ).scalar_one()
    assert memberships == 0
    privileges = admin_conn.execute(
        text(
            "SELECT has_schema_privilege(:v, 'app', 'CREATE') AS can_create, "
            "pg_has_role('fde_migrator', :v, 'MEMBER') AS migrator_member, "
            "r.rolcanlogin, r.rolsuper, r.rolbypassrls "
            "FROM pg_roles r WHERE r.rolname = :v"
        ),
        {"v": VALIDATOR},
    ).one()
    assert privileges.can_create is False
    assert privileges.migrator_member is False
    assert (privileges.rolcanlogin, privileges.rolsuper, privileges.rolbypassrls) == (
        False,
        False,
        False,
    )


def test_constraint_triggers_are_deferred_on_both_tables(admin_conn: Connection) -> None:
    rows = admin_conn.execute(
        text(
            "SELECT c.relname, t.tgname, t.tgenabled, t.tgtype, con.contype, "
            "con.condeferrable, con.condeferred "
            "FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
            "JOIN pg_constraint con ON con.oid = t.tgconstraint "
            "WHERE t.tgfoid = 'app.trg_verify_transfer_balance()'::regprocedure"
        )
    ).all()
    deferred = {r.relname: r for r in rows}
    assert set(deferred) == set(VALIDATED_TABLES)
    for table, r in deferred.items():
        assert r.tgname == f"{table}_verify_transfer_balance"
        assert (r.contype, r.condeferrable, r.condeferred, r.tgenabled) == ("t", True, True, "O")
        # ROW (1) | INSERT (4) | DELETE (8) | UPDATE (16), AFTER (no BEFORE bit 2).
        assert r.tgtype == 1 | 4 | 8 | 16


def test_tables_owned_by_migrator_with_forced_rls(admin_conn: Connection) -> None:
    rows = admin_conn.execute(
        text(
            "SELECT c.relname, pg_get_userbyid(c.relowner) AS owner, "
            "c.relrowsecurity, c.relforcerowsecurity "
            "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'app' AND c.relkind = 'r' AND c.relname = ANY(:t)"
        ),
        {"t": list(M4_TABLES)},
    ).all()
    assert {
        r.relname: (r.owner, r.relrowsecurity, r.relforcerowsecurity) for r in rows
    } == dict.fromkeys(M4_TABLES, ("fde_migrator", True, True))


def test_policies_are_fail_closed(admin_conn: Connection) -> None:
    rows = admin_conn.execute(
        text(
            "SELECT tablename, policyname, permissive, roles::text[] AS roles, cmd, qual, "
            "with_check FROM pg_policies WHERE schemaname = 'app' AND tablename = ANY(:t)"
            # The purge executor's policies (Milestone 11) are checked in test_m11_schema_rls.py.
            " AND policyname NOT LIKE '%\\_deletion\\_executor'"
        ),
        {"t": list(M4_TABLES)},
    ).all()
    policies = {(r.tablename, r.policyname): r for r in rows}
    expected = {(t, f"{t}_owner_isolation") for t in M4_TABLES} | {
        (t, f"{t}_integrity_validator_read") for t in VALIDATED_TABLES
    }
    assert set(policies) == expected
    for (table, name), r in policies.items():
        assert r.permissive == "PERMISSIVE"
        assert r.qual == POLICY_EXPR
        if name.endswith("_owner_isolation"):
            assert (r.roles, r.cmd, r.with_check) == (["fde_rls_user"], "ALL", POLICY_EXPR)
        else:
            assert (r.roles, r.cmd, r.with_check) == ([VALIDATOR], "SELECT", None), table


def _privileges(admin_conn: Connection, role: str, table: str) -> set[str]:
    return {
        privilege
        for privilege in ALL_PRIVILEGES
        if admin_conn.execute(
            text("SELECT has_table_privilege(:r, :t, :p)"),
            {"r": role, "t": f"app.{table}", "p": privilege},
        ).scalar_one()
    }


@pytest.mark.parametrize("table", M4_TABLES)
def test_rls_user_never_has_delete(admin_conn: Connection, table: str) -> None:
    assert _privileges(admin_conn, "fde_rls_user", table) == {"SELECT", "INSERT", "UPDATE"}


@pytest.mark.parametrize("table", M4_TABLES)
def test_validator_reads_only_what_it_checks(admin_conn: Connection, table: str) -> None:
    expected = {"SELECT"} if table in VALIDATED_TABLES else set()
    assert _privileges(admin_conn, VALIDATOR, table) == expected


@pytest.mark.parametrize("role", NO_PRIVILEGE_ROLES)
def test_other_roles_have_no_table_privileges(admin_conn: Connection, role: str) -> None:
    for table in M4_TABLES:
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


def test_category_fk_sets_only_category_id_null(admin_conn: Connection) -> None:
    row = admin_conn.execute(
        text(
            "SELECT pg_get_constraintdef(c.oid) AS definition, c.confdeltype, "
            "ARRAY(SELECT a.attname::text FROM unnest(c.confdelsetcols) k(attnum) "
            "JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.attnum) AS set_cols "
            "FROM pg_constraint c WHERE c.conname = :name"
        ),
        {"name": "fk_transactions_user_id_category_id_categories"},
    ).one()
    assert row.confdeltype == "n"  # SET NULL
    assert row.set_cols == ["category_id"]
    assert row.definition == (
        "FOREIGN KEY (user_id, category_id) REFERENCES app.categories(user_id, id) "
        "ON DELETE SET NULL (category_id)"
    )


def test_transfer_leg_index_is_partial_and_unique(admin_conn: Connection) -> None:
    definition = admin_conn.execute(
        text("SELECT pg_get_indexdef('app.ux_transactions_user_id_transfer_id_txn_type'::regclass)")
    ).scalar_one()
    assert definition == (
        "CREATE UNIQUE INDEX ux_transactions_user_id_transfer_id_txn_type ON app.transactions "
        "USING btree (user_id, transfer_id, txn_type) WHERE (transfer_id IS NOT NULL)"
    )


def test_decision_fks_are_account_aware(admin_conn: Connection) -> None:
    rows: dict[str, str] = dict(
        admin_conn.execute(
            text(
                "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conrelid = 'app.snapshot_transaction_decisions'::regclass AND contype = 'f'"
            )
        ).all()
    )
    assert rows == {
        "fk_snapshot_transaction_decisions_user_id_balance_snapshots": (
            "FOREIGN KEY (user_id, account_id, snapshot_id) "
            "REFERENCES app.balance_snapshots(user_id, account_id, id)"
        ),
        "fk_snapshot_transaction_decisions_user_id_transactions": (
            "FOREIGN KEY (user_id, account_id, transaction_id) "
            "REFERENCES app.transactions(user_id, account_id, id)"
        ),
    }


# --- deferred transfer validator (ADR-0006) ------------------------------------------------


def test_balanced_transfer_commits(
    api_conn: Connection, admin_conn: Connection, owner: Owner
) -> None:
    transfer = write_valid_transfer(api_conn, owner)
    assert count_rows(admin_conn, "transfers", owner.user_id) == 1
    assert count_rows(admin_conn, "transactions", owner.user_id) == 2
    # Voiding the header and both legs together is consistent too.
    with rls_tx(api_conn, owner.user_id):
        api_conn.execute(
            text("UPDATE app.transfers SET status = 'VOIDED', voided_at = now() WHERE id = :id"),
            {"id": transfer["id"]},
        )
        api_conn.execute(
            text(
                "UPDATE app.transactions SET status = 'VOIDED', voided_at = now() "
                "WHERE transfer_id = :id"
            ),
            {"id": transfer["id"]},
        )


def test_transfer_without_legs_fails_at_commit(
    api_conn: Connection, admin_conn: Connection, owner: Owner
) -> None:
    with fails_at_commit(api_conn, owner.user_id) as conn:
        conn.execute(INSERT_TRANSFER, transfer_row(owner))
    assert count_rows(admin_conn, "transfers", owner.user_id) == 0


@pytest.mark.parametrize("only", ["TRANSFER_OUT", "TRANSFER_IN"])
def test_transfer_with_one_leg_fails_at_commit(
    api_conn: Connection, admin_conn: Connection, owner: Owner, only: str
) -> None:
    transfer = transfer_row(owner)
    with fails_at_commit(api_conn, owner.user_id) as conn:
        conn.execute(INSERT_TRANSFER, transfer)
        conn.execute(INSERT_TRANSACTION, leg(transfer, only))
    assert count_rows(admin_conn, "transfers", owner.user_id) == 0
    assert count_rows(admin_conn, "transactions", owner.user_id) == 0


@pytest.mark.parametrize(
    ("bad_leg", "override"),
    [
        ("TRANSFER_IN", {"amount_inr": "249.99"}),
        ("TRANSFER_OUT", {"txn_date": "2026-03-02"}),
        ("TRANSFER_OUT", {"account_id": "TO"}),  # the debit leg on the destination account
        ("TRANSFER_IN", {"account_id": "FROM"}),  # the credit leg on the source account
    ],
    ids=["amount", "date", "out-account", "in-account"],
)
def test_mismatched_leg_fails_at_commit(
    api_conn: Connection,
    admin_conn: Connection,
    owner: Owner,
    bad_leg: str,
    override: dict[str, str],
) -> None:
    transfer = transfer_row(owner)
    resolved = {
        key: {"TO": transfer["to_account_id"], "FROM": transfer["from_account_id"]}.get(
            value, value
        )
        for key, value in override.items()
    }
    with fails_at_commit(api_conn, owner.user_id) as conn:
        conn.execute(INSERT_TRANSFER, transfer)
        for txn_type in ("TRANSFER_OUT", "TRANSFER_IN"):
            extra = resolved if txn_type == bad_leg else {}
            conn.execute(INSERT_TRANSACTION, leg(transfer, txn_type, **extra))
    assert count_rows(admin_conn, "transfers", owner.user_id) == 0
    assert count_rows(admin_conn, "transactions", owner.user_id) == 0


@pytest.mark.parametrize("txn_type", ["TRANSFER_OUT", "TRANSFER_IN"])
def test_voiding_one_leg_fails_at_commit(
    api_conn: Connection,
    admin_conn: Connection,
    owner: Owner,
    txn_type: str,
) -> None:
    transfer = write_valid_transfer(api_conn, owner)
    with fails_at_commit(api_conn, owner.user_id) as conn:
        conn.execute(
            text(
                "UPDATE app.transactions SET status = 'VOIDED', voided_at = now() "
                "WHERE transfer_id = :id AND txn_type = :t"
            ),
            {"id": transfer["id"], "t": txn_type},
        )
    admin_conn.rollback()
    statuses = admin_conn.execute(
        text("SELECT status FROM app.transactions WHERE transfer_id = :id"), {"id": transfer["id"]}
    ).scalars()
    assert sorted(statuses) == ["POSTED", "POSTED"]
    admin_conn.rollback()


def test_voiding_only_the_header_or_changing_its_amount_fails(
    api_conn: Connection, owner: Owner
) -> None:
    transfer = write_valid_transfer(api_conn, owner)
    with fails_at_commit(api_conn, owner.user_id) as conn:
        conn.execute(
            text("UPDATE app.transfers SET status = 'VOIDED', voided_at = now() WHERE id = :id"),
            {"id": transfer["id"]},
        )
    with fails_at_commit(api_conn, owner.user_id) as conn:
        conn.execute(
            text("UPDATE app.transfers SET amount_inr = 1.00 WHERE id = :id"),
            {"id": transfer["id"]},
        )
    with fails_at_commit(api_conn, owner.user_id) as conn:
        conn.execute(
            text("UPDATE app.transactions SET amount_inr = 1.00 WHERE transfer_id = :id"),
            {"id": transfer["id"]},
        )


def test_set_constraints_immediate_raises_at_the_statement(
    api_conn: Connection, owner: Owner
) -> None:
    transfer = transfer_row(owner)
    with pytest.raises(DBAPIError) as exc, rls_tx(api_conn, owner.user_id):  # noqa: PT012  # the error is raised by the statement sequence
        api_conn.execute(INSERT_TRANSFER, transfer)
        api_conn.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    assert sqlstate(exc) == TRANSFER_INTEGRITY_VIOLATION


def test_duplicate_leg_type_is_rejected(api_conn: Connection, owner: Owner) -> None:
    transfer = transfer_row(owner)
    with pytest.raises(DBAPIError) as exc, rls_tx(api_conn, owner.user_id):  # noqa: PT012  # the error is raised by the statement sequence
        api_conn.execute(INSERT_TRANSFER, transfer)
        api_conn.execute(INSERT_TRANSACTION, leg(transfer, "TRANSFER_OUT"))
        api_conn.execute(INSERT_TRANSACTION, leg(transfer, "TRANSFER_OUT"))
    assert sqlstate(exc) == UNIQUE_VIOLATION


def test_validator_fails_closed_without_the_owner_context(
    api_conn: Connection, admin_conn: Connection, owner: Owner
) -> None:
    transfer = write_valid_transfer(api_conn, owner)
    admin_conn.rollback()
    # Even the superuser cannot change transfer data outside the owner's RLS
    # context: the validator could not see the rows it must check.
    admin_conn.execute(
        text("UPDATE app.transfers SET note = 'x' WHERE id = :id"), {"id": transfer["id"]}
    )
    with pytest.raises(DBAPIError) as exc:
        admin_conn.commit()
    assert sqlstate(exc) == TRANSFER_INTEGRITY_VIOLATION
    admin_conn.rollback()
    # Standalone transactions are not transfer data: no context needed.
    admin_conn.execute(INSERT_TRANSACTION, expense_row(owner, owner.account_a))
    admin_conn.commit()


def test_rls_user_cannot_delete_or_truncate(api_conn: Connection, owner: Owner) -> None:
    write_valid_transfer(api_conn, owner)
    for statement in (
        "DELETE FROM app.transactions",
        "DELETE FROM app.transfers",
        "DELETE FROM app.snapshot_transaction_decisions",
        "TRUNCATE app.transactions",
    ):
        with pytest.raises(DBAPIError) as exc, rls_tx(api_conn, owner.user_id):
            api_conn.execute(text(statement))
        assert sqlstate(exc) == INSUFFICIENT_PRIVILEGE, statement


# --- CHECK constraints -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "override",
    [
        {"direction": "CREDIT"},  # EXPENSE must debit
        {"txn_type": "TRANSFER_OUT"},  # transfer types need transfer_id
        {"amount_inr": "0.00"},
        {"txn_type": "PAYMENT"},
    ],
)
def test_transaction_checks(api_conn: Connection, owner: Owner, override: dict[str, str]) -> None:
    with pytest.raises(DBAPIError) as exc, rls_tx(api_conn, owner.user_id):
        api_conn.execute(INSERT_TRANSACTION, expense_row(owner, owner.account_a, **override))
    assert sqlstate(exc) == CHECK_VIOLATION


# --- tenant isolation and composite FKs ------------------------------------------------------


def test_other_user_sees_nothing_and_cannot_write_as_owner(
    api_conn: Connection, admin_conn: Connection, owner: Owner
) -> None:
    write_valid_transfer(api_conn, owner)
    other = Owner(admin_conn)
    with rls_tx(api_conn, other.user_id):
        for table in M4_TABLES:
            seen = api_conn.execute(text(f"SELECT count(*) FROM app.{table}")).scalar_one()  # noqa: S608
            assert seen == 0, table
        updated = api_conn.execute(text("UPDATE app.transactions SET note = 'x'")).rowcount
        assert updated == 0
    with rls_tx(api_conn, None):
        assert api_conn.execute(text("SELECT count(*) FROM app.transactions")).scalar_one() == 0
    with pytest.raises(DBAPIError) as exc, rls_tx(api_conn, other.user_id):
        api_conn.execute(INSERT_TRANSACTION, expense_row(owner, owner.account_a))
    assert sqlstate(exc) == INSUFFICIENT_PRIVILEGE  # WITH CHECK


def test_transaction_cannot_reference_another_users_account(
    api_conn: Connection, admin_conn: Connection, owner: Owner
) -> None:
    other = Owner(admin_conn)
    with pytest.raises(DBAPIError) as exc, rls_tx(api_conn, owner.user_id):
        api_conn.execute(INSERT_TRANSACTION, expense_row(owner, other.account_a))
    assert sqlstate(exc) == FOREIGN_KEY_VIOLATION


def _snapshot(api_conn: Connection, owner: Owner, account_id: str) -> str:
    values = snapshot_values(owner.user_id, account_id)
    with rls_tx(api_conn, owner.user_id):
        api_conn.execute(INSERT_SNAPSHOT, values)
    return str(values["id"])


def _expense(api_conn: Connection, owner: Owner, account_id: str) -> str:
    row = expense_row(owner, account_id)
    with rls_tx(api_conn, owner.user_id):
        api_conn.execute(INSERT_TRANSACTION, row)
    return str(row["id"])


def test_decision_requires_snapshot_and_transaction_on_the_same_account(
    api_conn: Connection, owner: Owner
) -> None:
    snapshot_a = _snapshot(api_conn, owner, owner.account_a)
    txn_a = _expense(api_conn, owner, owner.account_a)
    txn_b = _expense(api_conn, owner, owner.account_b)

    with rls_tx(api_conn, owner.user_id):
        api_conn.execute(
            INSERT_DECISION,
            {
                "user_id": owner.user_id,
                "account_id": owner.account_a,
                "snapshot_id": snapshot_a,
                "transaction_id": txn_a,
            },
        )
    # Snapshot on account A, transaction on account B: rejected whichever
    # account the row claims.
    for claimed in (owner.account_a, owner.account_b):
        with pytest.raises(DBAPIError) as exc, rls_tx(api_conn, owner.user_id):
            api_conn.execute(
                INSERT_DECISION,
                {
                    "user_id": owner.user_id,
                    "account_id": claimed,
                    "snapshot_id": snapshot_a,
                    "transaction_id": txn_b,
                },
            )
        assert sqlstate(exc) == FOREIGN_KEY_VIOLATION, claimed


def test_one_decision_per_snapshot_and_transaction(api_conn: Connection, owner: Owner) -> None:
    snapshot_a = _snapshot(api_conn, owner, owner.account_a)
    txn_a = _expense(api_conn, owner, owner.account_a)
    values = {
        "user_id": owner.user_id,
        "account_id": owner.account_a,
        "snapshot_id": snapshot_a,
        "transaction_id": txn_a,
    }
    with rls_tx(api_conn, owner.user_id):
        api_conn.execute(INSERT_DECISION, values)
    with pytest.raises(DBAPIError) as exc, rls_tx(api_conn, owner.user_id):
        api_conn.execute(INSERT_DECISION, values)
    assert sqlstate(exc) == UNIQUE_VIOLATION


def test_deleting_a_category_clears_only_category_id(
    api_conn: Connection, admin_conn: Connection, owner: Owner
) -> None:
    admin_conn.rollback()
    category_id = admin_conn.execute(
        text(
            "INSERT INTO app.categories (user_id, name, kind) VALUES (:u, 'Food', 'EXPENSE') "
            "RETURNING id"
        ),
        {"u": owner.user_id},
    ).scalar_one()
    admin_conn.commit()
    row = expense_row(owner, owner.account_a, category_id=str(category_id))
    with rls_tx(api_conn, owner.user_id):
        api_conn.execute(INSERT_TRANSACTION, row)
    # Only the superuser can delete (no application role has DELETE on categories).
    admin_conn.execute(text("DELETE FROM app.categories WHERE id = :id"), {"id": category_id})
    admin_conn.commit()
    after = admin_conn.execute(
        text("SELECT user_id::text, category_id FROM app.transactions WHERE id = :id"),
        {"id": row["id"]},
    ).one()
    admin_conn.rollback()
    assert (after.user_id, after.category_id) == (owner.user_id, None)
