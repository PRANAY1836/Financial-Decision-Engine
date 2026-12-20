"""Read-only loads for the cash-flow / Safe-to-Spend engine (Milestone 7).

Every query runs inside the caller's RLS-bound transaction and also filters
on ``user_id`` (defence in depth). Rows are converted straight into the pure
engine's input dataclasses (``app.domain.cashflow``); nothing is written.

To keep the load proportional to what the engine can use, transactions and
manual settlements dated before an account's anchor ``snapshot_date`` are
skipped (the anchor already contains them), except a transaction with an
explicit decision for that anchor (a decision always wins).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import and_, false, or_, select
from sqlalchemy.orm import Session

from app.domain.cashflow import (
    AccountInput,
    DecisionInput,
    EarmarkInput,
    OccurrenceInput,
    SnapshotInput,
    TransactionInput,
)
from app.models.account import Account
from app.models.balance_snapshot import BalanceSnapshot
from app.models.planned_savings_allocation import PlannedSavingsAllocation
from app.models.savings_goal import SavingsGoal
from app.models.scheduled_occurrence import ScheduledOccurrence
from app.models.snapshot_transaction_decision import SnapshotTransactionDecision
from app.models.transaction import Transaction
from app.repositories.balance_snapshots import BalanceSnapshotRepository


def _from_anchor_date(
    account_column: Any, date_column: Any, anchors: Mapping[UUID, SnapshotInput | None]
) -> Any:
    """Rows on accounts without an anchor, or dated on/after their anchor's snapshot date."""
    unanchored = [account_id for account_id, anchor in anchors.items() if anchor is None]
    conditions = [account_column.in_(unanchored)] if unanchored else []
    conditions.extend(
        and_(account_column == account_id, date_column >= anchor.snapshot_date)
        for account_id, anchor in anchors.items()
        if anchor is not None
    )
    return or_(false(), *conditions)


class CashflowInputRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def active_accounts(self, user_id: UUID) -> list[AccountInput]:
        statement = (
            select(Account)
            .where(Account.user_id == user_id, Account.is_archived.is_(False))
            .order_by(Account.name, Account.id)
        )
        return [
            AccountInput(a.id, a.name, a.account_type, a.is_archived)
            for a in self._session.execute(statement).scalars()
        ]

    def anchors(
        self, user_id: UUID, account_ids: Sequence[UUID], as_of: datetime
    ) -> dict[UUID, SnapshotInput | None]:
        """Per account: the latest snapshot effective at or before ``as_of`` (ADR-0001)."""
        latest = BalanceSnapshotRepository(self._session).latest_for_accounts(
            user_id, account_ids, as_of
        )
        return {account_id: _snapshot_input(latest.get(account_id)) for account_id in account_ids}

    def decisions(self, user_id: UUID, snapshot_ids: Sequence[UUID]) -> list[DecisionInput]:
        if not snapshot_ids:
            return []
        statement = select(SnapshotTransactionDecision).where(
            SnapshotTransactionDecision.user_id == user_id,
            SnapshotTransactionDecision.snapshot_id.in_(list(snapshot_ids)),
        )
        return [
            DecisionInput(d.snapshot_id, d.transaction_id, d.decision)
            for d in self._session.execute(statement).scalars()
        ]

    def transactions(
        self,
        user_id: UUID,
        anchors: Mapping[UUID, SnapshotInput | None],
        decided_ids: Sequence[UUID],
        through: date,
    ) -> list[TransactionInput]:
        """Non-voided transactions the anchors do not already cover, dated up to ``through``."""
        if not anchors:
            return []
        relevant = _from_anchor_date(Transaction.account_id, Transaction.txn_date, anchors)
        if decided_ids:
            relevant = or_(relevant, Transaction.id.in_(list(decided_ids)))
        statement = (
            select(Transaction)
            .where(
                Transaction.user_id == user_id,
                Transaction.account_id.in_(list(anchors)),
                Transaction.status != "VOIDED",
                Transaction.txn_date <= through,
                relevant,
            )
            .order_by(Transaction.txn_date, Transaction.id)
        )
        return [
            TransactionInput(
                id=t.id,
                account_id=t.account_id,
                direction=t.direction,
                amount_inr=t.amount_inr,
                txn_date=t.txn_date,
                status=t.status,
                title=t.merchant_or_title,
                txn_time_at=t.txn_time_at,
                transfer_id=t.transfer_id,
            )
            for t in self._session.execute(statement).scalars()
        ]

    def occurrences(
        self, user_id: UUID, anchors: Mapping[UUID, SnapshotInput | None], through: date
    ) -> list[OccurrenceInput]:
        """``PENDING`` occurrences up to ``through`` and uncovered manual settlements."""
        if not anchors:
            return []
        pending = and_(
            ScheduledOccurrence.status == "PENDING",
            ScheduledOccurrence.expected_date <= through,
        )
        manual = and_(
            ScheduledOccurrence.status == "SETTLED_MANUAL_NO_TXN",
            _from_anchor_date(
                ScheduledOccurrence.account_id, ScheduledOccurrence.settled_date, anchors
            ),
        )
        statement = (
            select(ScheduledOccurrence)
            .where(
                ScheduledOccurrence.user_id == user_id,
                ScheduledOccurrence.account_id.in_(list(anchors)),
                or_(pending, manual),
            )
            .order_by(ScheduledOccurrence.expected_date, ScheduledOccurrence.id)
        )
        return [
            OccurrenceInput(
                id=o.id,
                account_id=o.account_id,
                title=o.title,
                occurrence_type=o.occurrence_type,
                expected_date=o.expected_date,
                expected_amount_inr=o.expected_amount_inr,
                status=o.status,
                certainty=o.certainty,
                settled_date=o.settled_date,
                settled_amount_inr=o.settled_amount_inr,
            )
            for o in self._session.execute(statement).scalars()
        ]

    def earmarks(self, user_id: UUID, through: date) -> list[EarmarkInput]:
        """``PLANNED``/``COMPLETED`` EARMARK allocations on non-archived goals up to ``through``."""
        statement = (
            select(PlannedSavingsAllocation, SavingsGoal.name)
            .join(
                SavingsGoal,
                and_(
                    SavingsGoal.user_id == PlannedSavingsAllocation.user_id,
                    SavingsGoal.id == PlannedSavingsAllocation.goal_id,
                ),
            )
            .where(
                PlannedSavingsAllocation.user_id == user_id,
                PlannedSavingsAllocation.allocation_mode == "EARMARK",
                PlannedSavingsAllocation.status.in_(("PLANNED", "COMPLETED")),
                PlannedSavingsAllocation.allocation_date <= through,
                SavingsGoal.is_archived.is_(False),
            )
            .order_by(PlannedSavingsAllocation.allocation_date, PlannedSavingsAllocation.id)
        )
        return [
            EarmarkInput(
                id=allocation.id,
                goal_id=allocation.goal_id,
                goal_name=goal_name,
                allocation_date=allocation.allocation_date,
                amount_inr=allocation.amount_inr,
                status=allocation.status,
            )
            for allocation, goal_name in self._session.execute(statement)
        ]


def _snapshot_input(snapshot: BalanceSnapshot | None) -> SnapshotInput | None:
    if snapshot is None:
        return None
    return SnapshotInput(
        id=snapshot.id,
        account_id=snapshot.account_id,
        balance_inr=snapshot.balance_inr,
        boundary_mode=snapshot.boundary_mode,
        cutoff_rank=snapshot.cutoff_rank,
        snapshot_date=snapshot.snapshot_date,
        normalized_effective_at=snapshot.normalized_effective_at,
        created_at=snapshot.created_at,
    )
