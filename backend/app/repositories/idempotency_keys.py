"""Data access for ``app.idempotency_keys`` (Milestone 10, ADR-0009).

Every timestamp comparison uses the database clock (``now()``), the same clock
the ``BEFORE UPDATE`` guard trigger uses, never the service clock. Rows are
inserted, read under ``FOR UPDATE NOWAIT`` and updated; never deleted.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.idempotency_key import IdempotencyKey

LEASE = text("now() + interval '60 seconds'")
RETENTION = text("now() + interval '24 hours'")


@dataclass(frozen=True, slots=True)
class LockedKey:
    """An existing claim, locked by the caller's transaction, with its state at ``now()``."""

    id: UUID
    status: str
    request_hash: str
    response_status: int | None
    response_body: Any
    expired: bool  # expires_at <= now()
    lease_active: bool  # locked_until > now()


class IdempotencyKeyRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def insert_claim(  # noqa: PLR0913  # one argument per column of the claim
        self,
        *,
        user_id: UUID,
        method: str,
        route_template: str,
        idempotency_key: str,
        request_hash: str,
        claim_token: UUID,
    ) -> UUID | None:
        """``INSERT ... ON CONFLICT DO NOTHING``: the new row's id, or None if the key exists."""
        statement = (
            insert(IdempotencyKey)
            .values(
                user_id=user_id,
                method=method,
                route_template=route_template,
                idempotency_key=idempotency_key,
                request_hash=request_hash,
                claim_token=claim_token,
                status="IN_PROGRESS",
                locked_until=LEASE,
                expires_at=RETENTION,
            )
            .on_conflict_do_nothing(
                index_elements=["user_id", "method", "route_template", "idempotency_key"]
            )
            .returning(IdempotencyKey.id)
        )
        return self._session.execute(statement).scalar_one_or_none()

    def lock_existing(
        self, *, user_id: UUID, method: str, route_template: str, idempotency_key: str
    ) -> LockedKey | None:
        """``SELECT ... FOR UPDATE NOWAIT``; raises (SQLSTATE 55P03) if another holds the row."""
        now = func.now()
        statement = (
            select(
                IdempotencyKey.id,
                IdempotencyKey.status,
                IdempotencyKey.request_hash,
                IdempotencyKey.response_status,
                IdempotencyKey.response_body,
                (IdempotencyKey.expires_at <= now).label("expired"),
                (IdempotencyKey.locked_until > now).label("lease_active"),
            )
            .where(
                IdempotencyKey.user_id == user_id,
                IdempotencyKey.method == method,
                IdempotencyKey.route_template == route_template,
                IdempotencyKey.idempotency_key == idempotency_key,
            )
            .with_for_update(nowait=True)
        )
        row = self._session.execute(statement).one_or_none()
        if row is None:
            return None
        return LockedKey(
            id=row.id,
            status=row.status,
            request_hash=row.request_hash,
            response_status=row.response_status,
            response_body=row.response_body,
            expired=bool(row.expired),
            lease_active=bool(row.lease_active),
        )

    def reclaim(self, key_id: UUID, *, request_hash: str, claim_token: UUID) -> None:
        """Take over an expired or stale claim with a brand-new token and lease."""
        statement = (
            update(IdempotencyKey)
            .where(IdempotencyKey.id == key_id)
            .values(
                request_hash=request_hash,
                claim_token=claim_token,
                status="IN_PROGRESS",
                locked_until=LEASE,
                expires_at=RETENTION,
                response_status=None,
                response_body=None,
                completed_at=None,
                updated_at=func.now(),
            )
        )
        self._session.execute(statement)

    def complete(
        self, key_id: UUID, *, claim_token: UUID, response_status: int, response_body: Any
    ) -> int:
        """The fenced completion: rows updated (1, or 0 when the claim was lost)."""
        statement = (
            update(IdempotencyKey)
            .where(
                IdempotencyKey.id == key_id,
                IdempotencyKey.claim_token == claim_token,
                IdempotencyKey.status == "IN_PROGRESS",
            )
            .values(
                status="COMPLETED",
                response_status=response_status,
                response_body=response_body,
                completed_at=func.now(),
                updated_at=func.now(),
            )
            .execution_options(synchronize_session=False)
        )
        return int(self._session.execute(statement).rowcount)  # type: ignore[attr-defined]

    def release(self, key_id: UUID, *, claim_token: UUID) -> int:
        """End the lease of a claim the caller still holds, so a retry can re-claim at once."""
        statement = (
            update(IdempotencyKey)
            .where(
                IdempotencyKey.id == key_id,
                IdempotencyKey.claim_token == claim_token,
                IdempotencyKey.status == "IN_PROGRESS",
            )
            .values(locked_until=func.now(), updated_at=func.now())
            .execution_options(synchronize_session=False)
        )
        return int(self._session.execute(statement).rowcount)  # type: ignore[attr-defined]
