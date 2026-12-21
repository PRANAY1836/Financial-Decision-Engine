"""Alembic runs as fde_migrator into app.alembic_version (M1 baseline .. M11 account deletion).

Every upgrade and downgrade goes through infra/postgres/run-migrations.sh, like
CI: revision 0004 needs the wrapper's temporary fde_integrity_validator
membership and revision 0009 its temporary fde_deletion_executor membership,
which the wrapper always revokes again.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError, ProgrammingError

from tests.integration.migrations import migrate, run_migrations, wrapper_log

BACKEND_DIR = Path(__file__).resolve().parents[2]
HEAD = "0009_account_deletion_requests"
M10 = "0008_idempotency_and_audit_events"
M8 = "0007_purchase_scenarios"
M6 = "0006_savings_goals_and_csv_import"
M5 = "0005_budgets_recurring_occurrences"
M4 = "0004_transactions_transfers_decisions"
M3 = "0003_accounts_categories_snapshots"
M2 = "0002_user_profiles_and_rls"
BASELINE = "0001_baseline_app_schema"
HEAD_TABLES = {
    "alembic_version": "fde_migrator",
    "user_profiles": "fde_migrator",
    "accounts": "fde_migrator",
    "categories": "fde_migrator",
    "balance_snapshots": "fde_migrator",
    "transfers": "fde_migrator",
    "transactions": "fde_migrator",
    "snapshot_transaction_decisions": "fde_migrator",
    "budgets": "fde_migrator",
    "recurring_rules": "fde_migrator",
    "scheduled_occurrences": "fde_migrator",
    "savings_goals": "fde_migrator",
    "planned_savings_allocations": "fde_migrator",
    "csv_import_batches": "fde_migrator",
    "csv_import_rows": "fde_migrator",
    "purchase_scenarios": "fde_migrator",
    "idempotency_keys": "fde_migrator",
    "audit_events": "fde_migrator",
    "account_deletion_requests": "fde_migrator",
}
M11_ONLY_TABLES = {"account_deletion_requests"}
M10_ONLY_TABLES = {"idempotency_keys", "audit_events"}
M8_ONLY_TABLES = {"purchase_scenarios"}
M6_ONLY_TABLES = {
    "savings_goals",
    "planned_savings_allocations",
    "csv_import_batches",
    "csv_import_rows",
}
M5_ONLY_TABLES = {"budgets", "recurring_rules", "scheduled_occurrences"}
M10_TABLES = {name: owner for name, owner in HEAD_TABLES.items() if name not in M11_ONLY_TABLES}
M8_TABLES = {name: owner for name, owner in M10_TABLES.items() if name not in M10_ONLY_TABLES}
M6_TABLES = {name: owner for name, owner in M8_TABLES.items() if name not in M8_ONLY_TABLES}
M5_TABLES = {name: owner for name, owner in M6_TABLES.items() if name not in M6_ONLY_TABLES}
M4_TABLES = {name: owner for name, owner in M5_TABLES.items() if name not in M5_ONLY_TABLES}
M3_TABLES = {
    name: owner
    for name, owner in M4_TABLES.items()
    if name not in {"transfers", "transactions", "snapshot_transaction_decisions"}
}


@pytest.fixture
def alembic_config(db_env: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> Config:
    monkeypatch.setenv("DIRECT_DATABASE_URL", db_env["DIRECT_DATABASE_URL"])
    monkeypatch.chdir(BACKEND_DIR)
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.attributes["configure_logger"] = False  # keep pytest's logging intact
    return config


def _versions(conn: Connection) -> list[str]:
    return list(conn.execute(text("SELECT version_num FROM app.alembic_version")).scalars())


def _public_relations(conn: Connection) -> int:
    count = conn.execute(
        text(
            "SELECT count(*) FROM pg_catalog.pg_class c "
            "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public'"
        )
    ).scalar_one()
    assert isinstance(count, int)
    return count


def _app_tables(conn: Connection) -> dict[str, str]:
    rows = conn.execute(
        text("SELECT tablename, tableowner FROM pg_catalog.pg_tables WHERE schemaname = 'app'")
    )
    return {r.tablename: r.tableowner for r in rows}


def _policies(conn: Connection) -> int:
    count = conn.execute(
        text("SELECT count(*) FROM pg_catalog.pg_policies WHERE schemaname = 'app'")
    ).scalar_one()
    assert isinstance(count, int)
    return count


def _app_functions(conn: Connection) -> list[str]:
    rows = conn.execute(
        text(
            "SELECT p.proname FROM pg_catalog.pg_proc p "
            "JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = 'app'"
        )
    )
    return sorted(r.proname for r in rows)


def _forced_rls_tables(conn: Connection) -> set[str]:
    rows = conn.execute(
        text(
            "SELECT c.relname FROM pg_catalog.pg_class c "
            "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'app' AND c.relrowsecurity AND c.relforcerowsecurity"
        )
    )
    return {r.relname for r in rows}


def _has_import_batch_column(conn: Connection) -> bool:
    return bool(
        conn.execute(
            text(
                "SELECT count(*) FROM information_schema.columns WHERE table_schema = 'app' "
                "AND table_name = 'transactions' AND column_name = 'import_batch_id'"
            )
        ).scalar_one()
    )


def _validator_memberships(conn: Connection) -> int:
    """fde_migrator's memberships in either routine-owning role (always 0 at rest)."""
    count = conn.execute(
        text(
            "SELECT count(*) FROM pg_catalog.pg_auth_members am "
            "WHERE am.roleid IN ('fde_integrity_validator'::regrole, "
            "'fde_deletion_executor'::regrole) "
            "AND am.member = 'fde_migrator'::regrole"
        )
    ).scalar_one()
    assert isinstance(count, int)
    return count


def _assert_head(conn: Connection) -> None:
    conn.rollback()
    assert _versions(conn) == [HEAD]
    assert _app_tables(conn) == HEAD_TABLES
    # 1 (profiles) + 3 (M3) + 3 owner + 2 validator read policies (M4) + 3 (M5) + 4 (M6)
    # + 1 (M8) + 2 (M10) + 3 on account_deletion_requests and 17 executor policies (M11).
    assert _policies(conn) == 39
    assert _forced_rls_tables(conn) == set(HEAD_TABLES) - {"alembic_version"}
    assert _has_import_batch_column(conn)
    assert _app_functions(conn) == [
        "claim_deletion_job",
        "execute_user_purge",
        "record_auth_deletion_result",
        "requeue_failed_deletion",
        "sanitize_deletion_error",
        "trg_guard_account_deletion_transition",
        "trg_guard_idempotency_key_update",
        "trg_reject_future_snapshot_boundary",
        "trg_verify_transfer_balance",
    ]
    # Revision ids longer than Alembic's default varchar(32) fit (widened by 0003).
    width = conn.execute(
        text(
            "SELECT character_maximum_length FROM information_schema.columns "
            "WHERE table_schema = 'app' AND table_name = 'alembic_version' "
            "AND column_name = 'version_num'"
        )
    ).scalar_one()
    assert width == 64
    assert _public_relations(conn) == 0
    assert _validator_memberships(conn) == 0
    conn.rollback()  # never hold catalog/version-table locks across a migration


def _assert_m10(conn: Connection) -> None:
    conn.rollback()
    assert _versions(conn) == [M10]
    assert _app_tables(conn) == M10_TABLES
    assert _policies(conn) == 19
    assert _forced_rls_tables(conn) == set(M10_TABLES) - {"alembic_version"}
    assert _app_functions(conn) == [
        "trg_guard_idempotency_key_update",
        "trg_reject_future_snapshot_boundary",
        "trg_verify_transfer_balance",
    ]
    # Downgrading 0009 removes every executor policy and grant on the user tables.
    executor_grants = conn.execute(
        text(
            "SELECT count(*) FROM information_schema.role_table_grants "
            "WHERE table_schema = 'app' AND grantee = 'fde_deletion_executor'"
        )
    ).scalar_one()
    assert executor_grants == 0
    assert _public_relations(conn) == 0
    assert _validator_memberships(conn) == 0
    conn.rollback()


def _assert_m8(conn: Connection) -> None:
    conn.rollback()
    assert _versions(conn) == [M8]
    assert _app_tables(conn) == M8_TABLES
    assert _policies(conn) == 17
    assert _forced_rls_tables(conn) == set(M8_TABLES) - {"alembic_version"}
    assert _has_import_batch_column(conn)
    assert _app_functions(conn) == [
        "trg_reject_future_snapshot_boundary",
        "trg_verify_transfer_balance",
    ]
    assert _public_relations(conn) == 0
    assert _validator_memberships(conn) == 0
    conn.rollback()


def _assert_m6(conn: Connection) -> None:
    conn.rollback()
    assert _versions(conn) == [M6]
    assert _app_tables(conn) == M6_TABLES
    assert _policies(conn) == 16
    assert _forced_rls_tables(conn) == set(M6_TABLES) - {"alembic_version"}
    assert _has_import_batch_column(conn)
    assert _app_functions(conn) == [
        "trg_reject_future_snapshot_boundary",
        "trg_verify_transfer_balance",
    ]
    assert _public_relations(conn) == 0
    assert _validator_memberships(conn) == 0
    conn.rollback()


def _assert_m5(conn: Connection) -> None:
    conn.rollback()
    assert _versions(conn) == [M5]
    assert _app_tables(conn) == M5_TABLES
    assert _policies(conn) == 12
    assert _forced_rls_tables(conn) == set(M5_TABLES) - {"alembic_version"}
    assert not _has_import_batch_column(conn)
    assert _app_functions(conn) == [
        "trg_reject_future_snapshot_boundary",
        "trg_verify_transfer_balance",
    ]
    assert _public_relations(conn) == 0
    assert _validator_memberships(conn) == 0
    conn.rollback()


def _assert_m4(conn: Connection) -> None:
    conn.rollback()
    assert _versions(conn) == [M4]
    assert _app_tables(conn) == M4_TABLES
    assert _policies(conn) == 9
    assert _forced_rls_tables(conn) == set(M4_TABLES) - {"alembic_version"}
    assert _app_functions(conn) == [
        "trg_reject_future_snapshot_boundary",
        "trg_verify_transfer_balance",
    ]
    assert _public_relations(conn) == 0
    assert _validator_memberships(conn) == 0
    conn.rollback()


def _assert_m3(conn: Connection) -> None:
    conn.rollback()
    assert _versions(conn) == [M3]
    assert _app_tables(conn) == M3_TABLES
    assert _policies(conn) == 4
    assert _app_functions(conn) == ["trg_reject_future_snapshot_boundary"]
    assert _validator_memberships(conn) == 0
    conn.rollback()


def test_upgrade_downgrade_upgrade_round_trip(
    db_env: dict[str, str], alembic_config: Config, migrator_conn: Connection
) -> None:
    migrate(db_env, "upgrade", "head")
    _assert_head(migrator_conn)

    # 0009 -> 0008 (Milestone 11 alone), -> 0007 (10-11), -> 0006 (8-11), -> 0005 (6-11),
    # -> 0004 (5-11); back to head after each.
    for revision, assert_state in (
        (M10, _assert_m10),
        (M8, _assert_m8),
        (M6, _assert_m6),
        (M5, _assert_m5),
        (M4, _assert_m4),
    ):
        migrate(db_env, "downgrade", revision)
        assert_state(migrator_conn)
        migrate(db_env, "upgrade", "head")
        _assert_head(migrator_conn)

    # Milestone 4: down to 0003 (drops the validator-owned function) and up.
    migrate(db_env, "downgrade", M3)
    _assert_m3(migrator_conn)

    # Without the wrapper's temporary membership, fde_migrator cannot switch to
    # fde_integrity_validator, so 0004 fails and is rolled back completely.
    with pytest.raises(DBAPIError, match="permission denied to set role"):
        command.upgrade(alembic_config, "head")
    _assert_m3(migrator_conn)

    migrate(db_env, "upgrade", "head")
    _assert_head(migrator_conn)

    # Milestone 11: without the wrapper's temporary membership, fde_migrator
    # cannot switch to fde_deletion_executor either, so 0009 is rolled back.
    migrate(db_env, "downgrade", M10)
    _assert_m10(migrator_conn)
    with pytest.raises(DBAPIError, match="permission denied to set role"):
        command.upgrade(alembic_config, "head")
    _assert_m10(migrator_conn)
    migrate(db_env, "upgrade", "head")
    _assert_head(migrator_conn)

    # Milestones 3-11: back to Milestone 2 and forward again.
    migrate(db_env, "downgrade", M2)
    migrator_conn.rollback()
    assert _versions(migrator_conn) == [M2]
    assert _app_tables(migrator_conn) == {
        "alembic_version": "fde_migrator",
        "user_profiles": "fde_migrator",
    }
    assert _policies(migrator_conn) == 1
    assert _app_functions(migrator_conn) == []
    # Recreate Alembic's fresh-database width so 0003 must widen it again.
    migrator_conn.execute(
        text("ALTER TABLE app.alembic_version ALTER COLUMN version_num TYPE varchar(32)")
    )
    migrator_conn.commit()
    migrate(db_env, "upgrade", "head")
    _assert_head(migrator_conn)

    migrate(db_env, "downgrade", BASELINE)
    migrator_conn.rollback()
    assert _versions(migrator_conn) == [BASELINE]
    assert _app_tables(migrator_conn) == {"alembic_version": "fde_migrator"}
    assert _policies(migrator_conn) == 0
    migrator_conn.rollback()

    migrate(db_env, "upgrade", "head")
    _assert_head(migrator_conn)

    migrate(db_env, "downgrade", "base")
    migrator_conn.rollback()
    assert _versions(migrator_conn) == []
    assert _app_tables(migrator_conn) == {"alembic_version": "fde_migrator"}
    assert _validator_memberships(migrator_conn) == 0
    migrator_conn.rollback()

    migrate(db_env, "upgrade", "head")
    _assert_head(migrator_conn)


def test_failed_migration_still_revokes_the_temporary_membership(
    db_env: dict[str, str], migrator_conn: Connection
) -> None:
    migrate(db_env, "upgrade", "head")
    result = run_migrations(db_env, "upgrade", "no_such_revision")
    log = wrapper_log(result)
    assert result.returncode != 0
    # The EXIT trap ran the revoke and the fail-closed verification anyway.
    assert any("post-migration: verified" in line for line in log), log
    assert any("migration failed" in line for line in log), log
    migrator_conn.rollback()
    assert _validator_memberships(migrator_conn) == 0
    assert _versions(migrator_conn) == [HEAD]


def test_upgrade_refuses_non_migrator_role(
    alembic_config: Config, db_env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # fde_api_role cannot read or create app.alembic_version, and the baseline
    # revision itself refuses any current_user other than fde_migrator.
    monkeypatch.setenv("DIRECT_DATABASE_URL", db_env["DATABASE_URL"])
    with pytest.raises((ProgrammingError, RuntimeError)):
        command.upgrade(alembic_config, "head")
