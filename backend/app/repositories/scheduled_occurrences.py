"""Data access for ``app.scheduled_occurrences`` (insert, read, update; never delete).

List ordering matches ``ix_scheduled_occurrences_user_id_expected_date``:
``expected_date ASC, id ASC``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any
from uuid import UUID

from sqlalchemy import exists, func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models.scheduled_occurrence import ScheduledOccurrence
from app.models.transaction import Transaction


@dataclass(frozen=True, slots=True)
class OccurrenceFilters:
    from_date: date | None = None
    to_date: date | None = None
    status: str | None = None
    occurrence_type: str | None = None
    account_id: UUID | None = None
    rule_id: UUID | None = None


class ScheduledOccurrenceRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def create(self, user_id: UUID, values: dict[str, Any]) -> ScheduledOccurrence:
        statement = (
            insert(ScheduledOccurrence)
            .values(user_id=user_id, **values)
            .returning(ScheduledOccurrence)
        )
        return self._session.execute(statement).scalar_one()

    def insert_missing_for_rule(
        self, user_id: UUID, rule_id: UUID, dates: Sequence[date], values: dict[str, Any]
    ) -> int:
        """Insert one PENDING row per date; dates the rule already has are left alone."""
        if not dates:
            return 0
        rows = [
            {"user_id": user_id, "rule_id": rule_id, "expected_date": day, **values}
            for day in dates
        ]
        statement = (
            pg_insert(ScheduledOccurrence)
            .values(rows)
            .on_conflict_do_nothing(
                index_elements=[
                    ScheduledOccurrence.user_id,
                    ScheduledOccurrence.rule_id,
                    ScheduledOccurrence.expected_date,
                ],
                index_where=ScheduledOccurrence.rule_id.is_not(None),
            )
            .returning(ScheduledOccurrence.id)
        )
        return len(self._session.execute(statement).all())

    def get(
        self, user_id: UUID, occurrence_id: UUID, *, lock: bool = False
    ) -> ScheduledOccurrence | None:
        statement = select(ScheduledOccurrence).where(
            ScheduledOccurrence.user_id == user_id, ScheduledOccurrence.id == occurrence_id
        )
        if lock:
            statement = statement.with_for_update()
        return self._session.execute(
            statement.execution_options(populate_existing=True)
        ).scalar_one_or_none()

    def list_for_user(
        self, user_id: UUID, filters: OccurrenceFilters, *, limit: int, offset: int = 0
    ) -> list[ScheduledOccurrence]:
        statement = select(ScheduledOccurrence).where(ScheduledOccurrence.user_id == user_id)
        if filters.from_date is not None:
            statement = statement.where(ScheduledOccurrence.expected_date >= filters.from_date)
        if filters.to_date is not None:
            statement = statement.where(ScheduledOccurrence.expected_date <= filters.to_date)
        if filters.status is not None:
            statement = statement.where(ScheduledOccurrence.status == filters.status)
        if filters.occurrence_type is not None:
            statement = statement.where(
                ScheduledOccurrence.occurrence_type == filters.occurrence_type
            )
        if filters.account_id is not None:
            statement = statement.where(ScheduledOccurrence.account_id == filters.account_id)
        if filters.rule_id is not None:
            statement = statement.where(ScheduledOccurrence.rule_id == filters.rule_id)
        statement = (
            statement.order_by(
                ScheduledOccurrence.expected_date.asc(), ScheduledOccurrence.id.asc()
            )
            .limit(limit)
            .offset(offset)
        )
        return list(self._session.execute(statement).scalars())

    def pending_for_rule_from(
        self, user_id: UUID, rule_id: UUID, from_date: date
    ) -> list[ScheduledOccurrence]:
        """The rule's PENDING rows dated ``from_date`` or later, locked for update."""
        statement = (
            select(ScheduledOccurrence)
            .where(
                ScheduledOccurrence.user_id == user_id,
                ScheduledOccurrence.rule_id == rule_id,
                ScheduledOccurrence.status == "PENDING",
                ScheduledOccurrence.expected_date >= from_date,
            )
            .order_by(ScheduledOccurrence.expected_date, ScheduledOccurrence.id)
            .with_for_update()
        )
        return list(
            self._session.execute(statement.execution_options(populate_existing=True)).scalars()
        )

    def update(
        self, user_id: UUID, occurrence_ids: Sequence[UUID], values: dict[str, Any]
    ) -> list[ScheduledOccurrence]:
        if not occurrence_ids:
            return []
        statement = (
            update(ScheduledOccurrence)
            .where(
                ScheduledOccurrence.user_id == user_id,
                ScheduledOccurrence.id.in_(occurrence_ids),
            )
            .values(**values, updated_at=func.now())
            .returning(ScheduledOccurrence)
        )
        return list(
            self._session.execute(statement.execution_options(populate_existing=True)).scalars()
        )

    def reopen_matched_to(self, user_id: UUID, transaction_id: UUID) -> list[ScheduledOccurrence]:
        """Put the occurrence settled by ``transaction_id`` back to PENDING (ADR-0009 coupling)."""
        statement = (
            update(ScheduledOccurrence)
            .where(
                ScheduledOccurrence.user_id == user_id,
                ScheduledOccurrence.matched_transaction_id == transaction_id,
            )
            .values(
                status="PENDING",
                matched_transaction_id=None,
                settled_date=None,
                settled_amount_inr=None,
                settlement_timezone=None,
                settled_at=None,
                settlement_note=None,
                updated_at=func.now(),
            )
            .returning(ScheduledOccurrence)
        )
        return list(
            self._session.execute(statement.execution_options(populate_existing=True)).scalars()
        )

    def is_transaction_matched(self, user_id: UUID, transaction_id: UUID) -> bool:
        statement = select(
            exists().where(
                ScheduledOccurrence.user_id == user_id,
                ScheduledOccurrence.matched_transaction_id == transaction_id,
            )
        )
        return bool(self._session.execute(statement).scalar_one())

    def unmatched_transactions(
        self, user_id: UUID, *, txn_type: str, from_date: date, to_date: date
    ) -> list[Transaction]:
        """Non-voided, non-transfer ``txn_type`` transactions no occurrence links to yet."""
        already_matched = exists().where(
            ScheduledOccurrence.user_id == Transaction.user_id,
            ScheduledOccurrence.matched_transaction_id == Transaction.id,
        )
        statement = (
            select(Transaction)
            .where(
                Transaction.user_id == user_id,
                Transaction.txn_type == txn_type,
                Transaction.status != "VOIDED",
                Transaction.transfer_id.is_(None),
                Transaction.txn_date >= from_date,
                Transaction.txn_date <= to_date,
                ~already_matched,
            )
            .order_by(Transaction.txn_date, Transaction.id)
        )
        return list(self._session.execute(statement).scalars())
