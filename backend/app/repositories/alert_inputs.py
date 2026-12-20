"""Read-only loads for the alerts engine (Milestone 9), beyond the M7 cash-flow inputs.

Every query runs inside the caller's RLS-bound transaction and also filters
on ``user_id`` (defence in depth). Rows become the pure engine's input
dataclasses (``app.domain.alerts``); nothing is written.

* :meth:`AlertInputRepository.budgets`: the budgets for one month, with their
  category names.
* :meth:`AlertInputRepository.ledger_transactions`: the non-voided rows the
  engine needs, in one query: ``EXPENSE`` / ``REFUND`` rows in a budget
  category dated from the month start to ``d0`` (budget pace), and
  non-transfer ``EXPENSE`` / ``INCOME`` rows on the given accounts inside the
  match window (duplicate check). A row that fits both is returned once.
* :meth:`AlertInputRepository.matched_transaction_ids`: which of those rows a
  ``SETTLED_WITH_TXN`` occurrence already links to.
* :meth:`AlertInputRepository.occurrence_category_ids`: the category of each
  pending occurrence (the M7 occurrence input does not carry it).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any
from uuid import UUID

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.domain.alerts import BudgetInput, LedgerTransaction
from app.models.budget import Budget
from app.models.category import Category
from app.models.scheduled_occurrence import ScheduledOccurrence
from app.models.transaction import Transaction


@dataclass(frozen=True, slots=True)
class LedgerScope:
    """Which ledger rows to load (see :meth:`AlertInputRepository.ledger_transactions`)."""

    budget_category_ids: Sequence[UUID]
    month_start: date
    d0: date
    match_account_ids: Sequence[UUID] = ()
    match_from: date | None = None
    match_to: date | None = None


def _scope_conditions(scope: LedgerScope) -> list[Any]:
    conditions: list[Any] = []
    if scope.budget_category_ids:
        conditions.append(
            and_(
                Transaction.category_id.in_(list(scope.budget_category_ids)),
                Transaction.txn_type.in_(("EXPENSE", "REFUND")),
                Transaction.txn_date >= scope.month_start,
                Transaction.txn_date <= scope.d0,
            )
        )
    if scope.match_account_ids and scope.match_from is not None and scope.match_to is not None:
        conditions.append(
            and_(
                Transaction.account_id.in_(list(scope.match_account_ids)),
                Transaction.txn_type.in_(("EXPENSE", "INCOME")),
                Transaction.transfer_id.is_(None),
                Transaction.txn_date >= scope.match_from,
                Transaction.txn_date <= scope.match_to,
            )
        )
    return conditions


class AlertInputRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def budgets(self, user_id: UUID, month_start: date) -> list[BudgetInput]:
        statement = (
            select(Budget, Category.name)
            .join(
                Category,
                and_(Category.user_id == Budget.user_id, Category.id == Budget.category_id),
            )
            .where(Budget.user_id == user_id, Budget.month_start == month_start)
            .order_by(Category.name, Budget.id)
        )
        return [
            BudgetInput(
                budget_id=budget.id,
                category_id=budget.category_id,
                category_name=name,
                month_start=budget.month_start,
                limit_inr=budget.limit_inr,
            )
            for budget, name in self._session.execute(statement)
        ]

    def ledger_transactions(self, user_id: UUID, scope: LedgerScope) -> list[LedgerTransaction]:
        conditions = _scope_conditions(scope)
        if not conditions:
            return []
        statement = (
            select(Transaction)
            .where(
                Transaction.user_id == user_id,
                Transaction.status != "VOIDED",
                or_(*conditions),
            )
            .order_by(Transaction.txn_date, Transaction.id)
        )
        return [
            LedgerTransaction(
                id=t.id,
                account_id=t.account_id,
                category_id=t.category_id,
                txn_type=t.txn_type,
                status=t.status,
                transfer_id=t.transfer_id,
                txn_date=t.txn_date,
                amount_inr=t.amount_inr,
                title=t.merchant_or_title,
            )
            for t in self._session.execute(statement).scalars()
        ]

    def matched_transaction_ids(
        self, user_id: UUID, transaction_ids: Sequence[UUID]
    ) -> frozenset[UUID]:
        if not transaction_ids:
            return frozenset()
        statement = select(ScheduledOccurrence.matched_transaction_id).where(
            ScheduledOccurrence.user_id == user_id,
            ScheduledOccurrence.status == "SETTLED_WITH_TXN",
            ScheduledOccurrence.matched_transaction_id.in_(list(transaction_ids)),
        )
        return frozenset(
            txn_id for txn_id in self._session.execute(statement).scalars() if txn_id is not None
        )

    def occurrence_category_ids(
        self, user_id: UUID, occurrence_ids: Sequence[UUID]
    ) -> dict[UUID, UUID | None]:
        if not occurrence_ids:
            return {}
        statement = select(ScheduledOccurrence.id, ScheduledOccurrence.category_id).where(
            ScheduledOccurrence.user_id == user_id,
            ScheduledOccurrence.id.in_(list(occurrence_ids)),
        )
        return dict(self._session.execute(statement).all())
