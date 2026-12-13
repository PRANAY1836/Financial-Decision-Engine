"""Per-transaction PostgreSQL RLS binding for the runtime pool (ADR-0007).

The API connects as ``fde_api_role`` (NOINHERIT, no table privileges). Each
authenticated request runs in exactly one transaction which, before any
application query, executes::

    SET LOCAL ROLE fde_rls_user;
    SELECT set_config('app.current_user_id', :uid, true);

Both are transaction-scoped, so they end with COMMIT or ROLLBACK and can never
leak to the next request that reuses the pooled connection. Connection-level
``SET ROLE`` and ``set_config(..., false)`` are never used.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

RLS_ROLE = "fde_rls_user"
CURRENT_USER_SETTING = "app.current_user_id"

_SET_LOCAL_ROLE = text(f"SET LOCAL ROLE {RLS_ROLE}")
_SET_CURRENT_USER = text(f"SELECT set_config('{CURRENT_USER_SETTING}', :uid, true)")


def bind_rls_context(session: Session, user_id: UUID) -> None:
    """Bind the open transaction of ``session`` to ``user_id``.

    Must be called after the transaction has begun and before any other query.
    """
    if not session.in_transaction():
        raise RuntimeError("bind_rls_context requires an active transaction")
    session.execute(_SET_LOCAL_ROLE)
    session.execute(_SET_CURRENT_USER, {"uid": str(user_id)})
