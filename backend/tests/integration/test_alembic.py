"""Alembic runs as fde_migrator into app.alembic_version (M1 baseline, M2 profiles, M3 tables)."""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, text
from sqlalchemy.exc import ProgrammingError

BACKEND_DIR = Path(__file__).resolve().parents[2]
HEAD = "0003_accounts_categories_snapshots"
M2 = "0002_user_profiles_and_rls"
BASELINE = "0001_baseline_app_schema"
HEAD_TABLES = {
    "alembic_version": "fde_migrator",
    "user_profiles": "fde_migrator",
    "accounts": "fde_migrator",
    "categories": "fde_migrator",
    "balance_snapshots": "fde_migrator",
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


def _assert_head(conn: Connection) -> None:
    conn.rollback()
    assert _versions(conn) == [HEAD]
    assert _app_tables(conn) == HEAD_TABLES
    assert _policies(conn) == 4
    assert _forced_rls_tables(conn) == set(HEAD_TABLES) - {"alembic_version"}
    assert _app_functions(conn) == ["trg_reject_future_snapshot_boundary"]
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
    conn.rollback()  # never hold catalog/version-table locks across a migration


def test_upgrade_downgrade_upgrade_round_trip(
    alembic_config: Config, migrator_conn: Connection
) -> None:
    command.upgrade(alembic_config, "head")
    _assert_head(migrator_conn)

    # Milestone 3 alone: back to Milestone 2 and forward again.
    command.downgrade(alembic_config, M2)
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
    command.upgrade(alembic_config, "head")
    _assert_head(migrator_conn)

    command.downgrade(alembic_config, BASELINE)
    migrator_conn.rollback()
    assert _versions(migrator_conn) == [BASELINE]
    assert _app_tables(migrator_conn) == {"alembic_version": "fde_migrator"}
    assert _policies(migrator_conn) == 0
    migrator_conn.rollback()

    command.upgrade(alembic_config, "head")
    _assert_head(migrator_conn)

    command.downgrade(alembic_config, "base")
    migrator_conn.rollback()
    assert _versions(migrator_conn) == []
    assert _app_tables(migrator_conn) == {"alembic_version": "fde_migrator"}
    migrator_conn.rollback()

    command.upgrade(alembic_config, "head")
    _assert_head(migrator_conn)


def test_upgrade_refuses_non_migrator_role(
    alembic_config: Config, db_env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # fde_api_role cannot read or create app.alembic_version, and the baseline
    # revision itself refuses any current_user other than fde_migrator.
    monkeypatch.setenv("DIRECT_DATABASE_URL", db_env["DATABASE_URL"])
    with pytest.raises((ProgrammingError, RuntimeError)):
        command.upgrade(alembic_config, "head")
