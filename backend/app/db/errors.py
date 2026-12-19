"""Inspect PostgreSQL errors raised through SQLAlchemy (psycopg 3) without leaking them."""

from __future__ import annotations

from sqlalchemy.exc import DBAPIError

UNIQUE_VIOLATION = "23505"
SNAPSHOT_BOUNDARY_IN_FUTURE_SQLSTATE = "FDE01"  # raised by app.trg_reject_future_snapshot_boundary
# Raised at COMMIT by the deferred constraint triggers on app.trg_verify_transfer_balance.
TRANSFER_INTEGRITY_VIOLATION_SQLSTATE = "FDE02"


def sqlstate(exc: DBAPIError) -> str | None:
    value = getattr(exc.orig, "sqlstate", None)
    return value if isinstance(value, str) else None


def constraint_name(exc: DBAPIError) -> str | None:
    diag = getattr(exc.orig, "diag", None)
    value = getattr(diag, "constraint_name", None)
    return value if isinstance(value, str) else None


def is_unique_violation(exc: DBAPIError, constraint: str) -> bool:
    return sqlstate(exc) == UNIQUE_VIOLATION and constraint_name(exc) == constraint
