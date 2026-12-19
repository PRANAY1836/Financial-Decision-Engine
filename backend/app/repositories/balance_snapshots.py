"""Data access for ``app.balance_snapshots`` (append-only: insert and read).

Anchor ordering (ADR-0001): ``normalized_effective_at DESC, cutoff_rank DESC,
created_at DESC, id DESC``. It matches ``ix_balance_snapshots_anchor``.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import insert, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from app.models.balance_snapshot import BalanceSnapshot

ANCHOR_ORDER = (
    BalanceSnapshot.normalized_effective_at.desc(),
    BalanceSnapshot.cutoff_rank.desc(),
    BalanceSnapshot.created_at.desc(),
    BalanceSnapshot.id.desc(),
)


class BalanceSnapshotRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def create(self, user_id: UUID, account_id: UUID, values: dict[str, Any]) -> BalanceSnapshot:
        statement = (
            insert(BalanceSnapshot)
            .values(user_id=user_id, account_id=account_id, **values)
            .returning(BalanceSnapshot)
        )
        return self._session.execute(statement).scalar_one()

    def get_on_account(
        self, user_id: UUID, account_id: UUID, snapshot_id: UUID
    ) -> BalanceSnapshot | None:
        return self._session.execute(
            select(BalanceSnapshot).where(
                BalanceSnapshot.user_id == user_id,
                BalanceSnapshot.account_id == account_id,
                BalanceSnapshot.id == snapshot_id,
            )
        ).scalar_one_or_none()

    def list_for_account(
        self, user_id: UUID, account_id: UUID, *, limit: int
    ) -> list[BalanceSnapshot]:
        statement = (
            select(BalanceSnapshot)
            .where(BalanceSnapshot.user_id == user_id, BalanceSnapshot.account_id == account_id)
            .order_by(*ANCHOR_ORDER)
            .limit(limit)
        )
        return list(self._session.execute(statement).scalars())

    def latest_for_accounts(
        self, user_id: UUID, account_ids: Sequence[UUID], as_of: datetime
    ) -> dict[UUID, BalanceSnapshot]:
        """Anchor per account: the latest snapshot effective at or before ``as_of``."""
        if not account_ids:
            return {}
        statement = (
            select(BalanceSnapshot)
            .where(
                BalanceSnapshot.user_id == user_id,
                BalanceSnapshot.account_id.in_(list(account_ids)),
                BalanceSnapshot.normalized_effective_at <= as_of,
            )
            .ext(distinct_on(BalanceSnapshot.account_id))
            .order_by(BalanceSnapshot.account_id, *ANCHOR_ORDER)
        )
        return {row.account_id: row for row in self._session.execute(statement).scalars()}
