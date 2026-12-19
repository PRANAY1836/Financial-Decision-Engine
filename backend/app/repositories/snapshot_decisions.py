"""Data access for ``app.snapshot_transaction_decisions`` (upsert and read)."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models.snapshot_transaction_decision import SnapshotTransactionDecision


@dataclass(frozen=True, slots=True)
class DecisionKey:
    """One decision per (snapshot, transaction), both on the same account."""

    account_id: UUID
    snapshot_id: UUID
    transaction_id: UUID


class SnapshotDecisionRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def upsert(
        self, user_id: UUID, key: DecisionKey, *, decision: str, reason: str | None
    ) -> SnapshotTransactionDecision:
        """One decision per (snapshot, transaction): insert, or update the existing one."""
        insert_statement = pg_insert(SnapshotTransactionDecision).values(
            user_id=user_id,
            account_id=key.account_id,
            snapshot_id=key.snapshot_id,
            transaction_id=key.transaction_id,
            decision=decision,
            reason=reason,
        )
        statement = (
            insert_statement.on_conflict_do_update(
                index_elements=[
                    SnapshotTransactionDecision.user_id,
                    SnapshotTransactionDecision.snapshot_id,
                    SnapshotTransactionDecision.transaction_id,
                ],
                set_={
                    "decision": insert_statement.excluded.decision,
                    "reason": insert_statement.excluded.reason,
                    "updated_at": func.now(),
                },
            )
            .returning(SnapshotTransactionDecision)
            .execution_options(populate_existing=True)
        )
        return self._session.execute(statement).scalar_one()

    def list_for_snapshot(
        self, user_id: UUID, account_id: UUID, snapshot_id: UUID
    ) -> list[SnapshotTransactionDecision]:
        statement = (
            select(SnapshotTransactionDecision)
            .where(
                SnapshotTransactionDecision.user_id == user_id,
                SnapshotTransactionDecision.account_id == account_id,
                SnapshotTransactionDecision.snapshot_id == snapshot_id,
            )
            .order_by(SnapshotTransactionDecision.created_at, SnapshotTransactionDecision.id)
        )
        return list(self._session.execute(statement).scalars())
