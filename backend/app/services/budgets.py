"""Monthly category budgets (Milestone 5).

* ``PUT`` upserts the limit for one (EXPENSE category, month). The category
  must belong to the caller (404), be active (409 CATEGORY_ARCHIVED) and be an
  EXPENSE category (422 BUDGET_CATEGORY_MUST_BE_EXPENSE).
* ``spent_inr`` = non-voided EXPENSE minus non-voided REFUND transactions in
  that category and month (exact ``Decimal``); ``remaining_inr = limit -
  spent``; ``utilization_pct = spent / limit * 100`` rounded half-up to two
  decimals; ``is_over_budget = spent > limit``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.budget import Budget
from app.repositories.budgets import BudgetRepository, BudgetSummaryRow
from app.services.errors import not_found
from app.services.references import ReferenceChecks, budget_category_must_be_expense

PERCENT_PLACES = Decimal("0.01")


@dataclass(frozen=True, slots=True)
class BudgetSummary:
    budget: Budget
    category_name: str
    spent_inr: Decimal
    remaining_inr: Decimal
    utilization_pct: Decimal
    is_over_budget: bool


def summarize(row: BudgetSummaryRow) -> BudgetSummary:
    limit = row.budget.limit_inr
    spent = row.spent_inr
    utilization = (spent * 100 / limit).quantize(PERCENT_PLACES, rounding=ROUND_HALF_UP)
    return BudgetSummary(
        budget=row.budget,
        category_name=row.category_name,
        spent_inr=spent,
        remaining_inr=limit - spent,
        utilization_pct=utilization,
        is_over_budget=spent > limit,
    )


class BudgetService:
    def __init__(self, session: Session) -> None:
        self._budgets = BudgetRepository(session)
        self._refs = ReferenceChecks(session)

    def set_limit(
        self, user_id: UUID, *, category_id: UUID, month_start: date, limit_inr: Decimal
    ) -> BudgetSummary:
        category = self._refs.active_category(user_id, category_id)
        if category.kind != "EXPENSE":
            raise budget_category_must_be_expense()
        self._budgets.upsert(
            user_id, category_id=category_id, month_start=month_start, limit_inr=limit_inr
        )
        rows = self._budgets.summaries(user_id, month_start, category_id=category_id)
        return summarize(rows[0])

    def list_for_month(self, user_id: UUID, month_start: date) -> list[BudgetSummary]:
        return [summarize(row) for row in self._budgets.summaries(user_id, month_start)]

    def delete(self, user_id: UUID, budget_id: UUID) -> None:
        if not self._budgets.delete(user_id, budget_id):
            raise not_found("Budget")
