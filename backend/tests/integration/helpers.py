"""Shared helpers for the Milestone 3 integration tests."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from tests.jwt_factory import SigningKey, claims, mint

INSUFFICIENT_PRIVILEGE = "42501"
FOREIGN_KEY_VIOLATION = "23503"
CHECK_VIOLATION = "23514"
SNAPSHOT_BOUNDARY_IN_FUTURE = "FDE01"


@contextmanager
def rls_tx(conn: Connection, user_id: str | None) -> Iterator[Connection]:
    """One transaction as fde_rls_user (exactly like the API), optionally bound to a user."""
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


def bearer(key: SigningKey, user_id: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {mint(key, claims(user_id))}"}


def admin_seed_account(
    admin_conn: Connection, user_id: str, name: str = "Seeded", *, archived: bool = False
) -> str:
    """Superuser seed (bypasses RLS): profile + account for ``user_id``."""
    admin_conn.execute(
        text("INSERT INTO app.user_profiles (user_id) VALUES (:u) ON CONFLICT DO NOTHING"),
        {"u": user_id},
    )
    account_id = admin_conn.execute(
        text(
            "INSERT INTO app.accounts (user_id, name, account_type, is_archived) "
            "VALUES (:u, :n, 'BANK_SAVINGS', :a) RETURNING id"
        ),
        {"u": user_id, "n": name, "a": archived},
    ).scalar_one()
    admin_conn.commit()
    return str(account_id)


def snapshot_values(user_id: str, account_id: str, **overrides: Any) -> dict[str, Any]:
    """A valid END_OF_DAY snapshot row for 2026-01-01 in Asia/Kolkata."""
    values: dict[str, Any] = {
        "id": str(uuid.uuid4()),
        "user_id": user_id,
        "account_id": account_id,
        "balance_inr": "100.00",
        "balance_basis": "AVAILABLE",
        "boundary_mode": "END_OF_DAY",
        "cutoff_rank": 3,
        "snapshot_date": "2026-01-01",
        "snapshot_time_at": None,
        "snapshot_timezone": "Asia/Kolkata",
        "normalized_effective_at": "2026-01-01T18:29:59.999999+00:00",
    }
    values.update(overrides)
    return values


INSERT_SNAPSHOT = text(
    "INSERT INTO app.balance_snapshots (id, user_id, account_id, balance_inr, balance_basis, "
    "boundary_mode, cutoff_rank, snapshot_date, snapshot_time_at, snapshot_timezone, "
    "normalized_effective_at) VALUES (:id, :user_id, :account_id, :balance_inr, "
    ":balance_basis, :boundary_mode, :cutoff_rank, :snapshot_date, :snapshot_time_at, "
    ":snapshot_timezone, CAST(:normalized_effective_at AS timestamptz))"
)
