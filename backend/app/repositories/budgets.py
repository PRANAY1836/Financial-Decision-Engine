"""Data access for ``app.budgets`` (upsert, monthly summary, delete).

``spent_inr`` is computed in SQL with exact ``NUMERIC`` arithmetic: the sum of
non-voided ``EXPENSE`` transactions minus non-voided ``REFUND`` transactions
in the budget's category whose ``txn_date`` falls in the budget's month.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy import and_, case, delete, func, literal, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models.budget import Budget
from app.models.category import Category
from app.models.transaction import Transaction


@dataclass(frozen=True, slots=True)
class BudgetSummaryRow:
    budget: Budget
    category_name: str
    spent_inr: Decimal


def next_month(month_start: date) -> date:
    if month_start.month == 12:
        return date(month_start.year + 1, 1, 1)
    return date(month_start.year, month_start.month + 1, 1)


class BudgetRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def upsert(
        self, user_id: UUID, *, category_id: UUID, month_start: date, limit_inr: Decimal
    ) -> Budget:
        statement = (
            pg_insert(Budget)
            .values(
                user_id=user_id,
                category_id=category_id,
                month_start=month_start,
                limit_inr=limit_inr,
            )
            .on_conflict_do_update(
                index_elements=[Budget.user_id, Budget.category_id, Budget.month_start],
                set_={"limit_inr": limit_inr, "updated_at": func.now()},
            )
            .returning(Budget)
        )
        return self._session.execute(
            statement.execution_options(populate_existing=True)
        ).scalar_one()

    def summaries(
        self, user_id: UUID, month_start: date, *, category_id: UUID | None = None
    ) -> list[BudgetSummaryRow]:
        signed_amount = case(
            (Transaction.txn_type == "EXPENSE", Transaction.amount_inr),
            (Transaction.txn_type == "REFUND", -Transaction.amount_inr),
        )
        spent = func.coalesce(func.sum(signed_amount), literal(Decimal("0.00")))
        statement = (
            select(Budget, Category.name, spent)
            .join(
                Category,
                and_(Category.user_id == Budget.user_id, Category.id == Budget.category_id),
            )
            .outerjoin(
                Transaction,
                and_(
                    Transaction.user_id == Budget.user_id,
                    Transaction.category_id == Budget.category_id,
                    Transaction.txn_type.in_(("EXPENSE", "REFUND")),
                    Transaction.status != "VOIDED",
                    Transaction.txn_date >= Budget.month_start,
                    Transaction.txn_date < next_month(month_start),
                ),
            )
            .where(Budget.user_id == user_id, Budget.month_start == month_start)
            .group_by(Budget.id, Category.name)
            .order_by(Category.name, Budget.id)
        )
        if category_id is not None:
            statement = statement.where(Budget.category_id == category_id)
        rows = self._session.execute(statement.execution_options(populate_existing=True))
        return [BudgetSummaryRow(budget, name, Decimal(total)) for budget, name, total in rows]

    def delete(self, user_id: UUID, budget_id: UUID) -> bool:
        result = self._session.execute(
            delete(Budget)
            .where(Budget.user_id == user_id, Budget.id == budget_id)
            .returning(Budget.id)
        )
        return result.first() is not None
