"""Request/response models for monthly budgets (Milestone 5)."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from typing import Final
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.api.v1.schemas.common import UtcDateTime
from app.api.v1.schemas.money import InrAmount, PositiveInrAmount
from app.api.v1.schemas.snapshots import EARLIEST_SNAPSHOT_DATE, LATEST_SNAPSHOT_DATE
from app.core.errors import AppError
from app.services.budgets import BudgetSummary

MONTH_PATTERN: Final = r"^\d{4}-(0[1-9]|1[0-2])$"
_MONTH = re.compile(MONTH_PATTERN)


def parse_month(raw: str) -> date:
    """``YYYY-MM`` (years 2000-2999) -> the first day of that month, else 422."""
    if _MONTH.fullmatch(raw) is not None:
        month_start = date(int(raw[:4]), int(raw[5:7]), 1)
        if EARLIEST_SNAPSHOT_DATE <= month_start <= LATEST_SNAPSHOT_DATE:
            return month_start
    raise AppError(
        status_code=422,
        code="VALIDATION_ERROR",
        message="month must be YYYY-MM between 2000-01 and 2999-12.",
    )


def format_month(month_start: date) -> str:
    return f"{month_start.year:04d}-{month_start.month:02d}"


def format_percent(value: Decimal) -> str:
    """Exactly two decimals; ``-0.00`` is normalised to ``0.00``."""
    return f"{abs(value) if value.is_zero() else value:.2f}"


class BudgetUpsert(BaseModel):
    model_config = ConfigDict(extra="forbid")

    limit_inr: PositiveInrAmount


class BudgetResponse(BaseModel):
    id: UUID
    category_id: UUID
    category_name: str
    month: str
    month_start: date
    limit_inr: PositiveInrAmount
    spent_inr: InrAmount
    remaining_inr: InrAmount
    utilization_pct: str
    is_over_budget: bool
    created_at: UtcDateTime
    updated_at: UtcDateTime

    @classmethod
    def from_summary(cls, summary: BudgetSummary) -> BudgetResponse:
        budget = summary.budget
        return cls(
            id=budget.id,
            category_id=budget.category_id,
            category_name=summary.category_name,
            month=format_month(budget.month_start),
            month_start=budget.month_start,
            limit_inr=budget.limit_inr,
            spent_inr=summary.spent_inr,
            remaining_inr=summary.remaining_inr,
            utilization_pct=format_percent(summary.utilization_pct),
            is_over_budget=summary.is_over_budget,
            created_at=budget.created_at,
            updated_at=budget.updated_at,
        )
