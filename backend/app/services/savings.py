"""Savings goals and planned EARMARK allocations (Milestone 6; ADR-0006).

* Goal names are unique among the caller's active goals, case-insensitively
  (409 GOAL_NAME_CONFLICT, from ``ux_savings_goals_user_id_active_name``).
* ``dedicated_account_id`` and an allocation's ``source_account_id`` must be
  the caller's (404) active (409 ACCOUNT_ARCHIVED) account when set or changed.
* An archived goal is frozen: no allocation is added or edited
  (409 GOAL_ARCHIVED). The goal row is locked FOR SHARE while an allocation is
  written, so a concurrent archive cannot interleave.
* Totals per goal, in exact ``Decimal``: ``planned_total_inr`` (PLANNED),
  ``completed_total_inr`` (COMPLETED), ``earmarked_total_inr`` = both;
  SKIPPED allocations count nowhere. ``progress_pct = earmarked / target *
  100`` rounded half-up to two decimals (not capped at 100).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Final
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.db.errors import is_unique_violation
from app.models.planned_savings_allocation import PlannedSavingsAllocation
from app.models.savings_goal import SavingsGoal
from app.repositories.savings import AllocationRepository, GoalTotalsRow, SavingsGoalRepository
from app.services.errors import not_found
from app.services.references import ReferenceChecks

GOAL_NAME_INDEX: Final = "ux_savings_goals_user_id_active_name"
GOAL_NAME_CONFLICT: Final = "GOAL_NAME_CONFLICT"
GOAL_ARCHIVED: Final = "GOAL_ARCHIVED"
PERCENT_PLACES: Final = Decimal("0.01")
GOAL_FIELDS: Final = frozenset(
    {"name", "target_amount_inr", "target_date", "dedicated_account_id", "is_archived", "note"}
)
ALLOCATION_FIELDS: Final = frozenset(
    {"allocation_date", "amount_inr", "source_account_id", "status", "note"}
)


def goal_name_conflict() -> AppError:
    return AppError(
        status_code=409,
        code=GOAL_NAME_CONFLICT,
        message="An active savings goal with this name already exists.",
    )


def goal_archived() -> AppError:
    return AppError(
        status_code=409,
        code=GOAL_ARCHIVED,
        message="The savings goal is archived; unarchive it to change its allocations.",
    )


@dataclass(frozen=True, slots=True)
class GoalSummary:
    goal: SavingsGoal
    planned_total_inr: Decimal
    completed_total_inr: Decimal
    earmarked_total_inr: Decimal
    progress_pct: Decimal


def summarize(row: GoalTotalsRow) -> GoalSummary:
    earmarked = row.planned_total_inr + row.completed_total_inr
    progress = (earmarked * 100 / row.goal.target_amount_inr).quantize(
        PERCENT_PLACES, rounding=ROUND_HALF_UP
    )
    return GoalSummary(
        goal=row.goal,
        planned_total_inr=row.planned_total_inr,
        completed_total_inr=row.completed_total_inr,
        earmarked_total_inr=earmarked,
        progress_pct=progress,
    )


@dataclass(frozen=True, slots=True)
class NewGoal:
    name: str
    target_amount_inr: Decimal
    target_date: date | None = None
    dedicated_account_id: UUID | None = None
    note: str | None = None


@dataclass(frozen=True, slots=True)
class NewAllocation:
    allocation_date: date
    amount_inr: Decimal
    source_account_id: UUID | None = None
    note: str | None = None


class SavingsService:
    def __init__(self, session: Session) -> None:
        self._goals = SavingsGoalRepository(session)
        self._allocations = AllocationRepository(session)
        self._refs = ReferenceChecks(session)

    # --- goals -------------------------------------------------------------------------------

    def create_goal(self, user_id: UUID, data: NewGoal) -> GoalSummary:
        if data.dedicated_account_id is not None:
            self._refs.active_account(user_id, data.dedicated_account_id)
        try:
            goal = self._goals.create(
                user_id,
                {
                    "name": data.name,
                    "target_amount_inr": data.target_amount_inr,
                    "target_date": data.target_date,
                    "dedicated_account_id": data.dedicated_account_id,
                    "note": data.note,
                },
            )
        except IntegrityError as exc:
            if is_unique_violation(exc, GOAL_NAME_INDEX):
                raise goal_name_conflict() from None
            raise
        return self.get_goal(user_id, goal.id)

    def list_goals(self, user_id: UUID, *, include_archived: bool) -> list[GoalSummary]:
        rows = self._goals.with_totals(user_id, include_archived=include_archived)
        return [summarize(row) for row in rows]

    def get_goal(self, user_id: UUID, goal_id: UUID) -> GoalSummary:
        rows = self._goals.with_totals(user_id, goal_id=goal_id)
        if not rows:
            raise not_found("Savings goal")
        return summarize(rows[0])

    def update_goal(self, user_id: UUID, goal_id: UUID, changes: dict[str, Any]) -> GoalSummary:
        unexpected = set(changes) - GOAL_FIELDS
        if unexpected:
            raise ValueError(f"not updatable: {sorted(unexpected)}")
        goal = self._goals.get(user_id, goal_id)
        if goal is None:
            raise not_found("Savings goal")
        account_id = changes.get("dedicated_account_id")
        if account_id is not None and account_id != goal.dedicated_account_id:
            self._refs.active_account(user_id, account_id)
        try:
            updated = self._goals.update(user_id, goal_id, changes)
        except IntegrityError as exc:
            if is_unique_violation(exc, GOAL_NAME_INDEX):
                raise goal_name_conflict() from None
            raise
        if updated is None:  # pragma: no cover - the row was read above
            raise not_found("Savings goal")
        return self.get_goal(user_id, goal_id)

    # --- allocations -------------------------------------------------------------------------

    def add_allocation(
        self, user_id: UUID, goal_id: UUID, data: NewAllocation
    ) -> PlannedSavingsAllocation:
        self._active_goal(user_id, goal_id)
        if data.source_account_id is not None:
            self._refs.active_account(user_id, data.source_account_id)
        return self._allocations.create(
            user_id,
            {
                "goal_id": goal_id,
                "allocation_date": data.allocation_date,
                "amount_inr": data.amount_inr,
                "source_account_id": data.source_account_id,
                "note": data.note,
            },
        )

    def list_allocations(self, user_id: UUID, goal_id: UUID) -> list[PlannedSavingsAllocation]:
        if self._goals.get(user_id, goal_id) is None:
            raise not_found("Savings goal")
        return self._allocations.list_for_goal(user_id, goal_id)

    def update_allocation(
        self, user_id: UUID, allocation_id: UUID, changes: dict[str, Any]
    ) -> PlannedSavingsAllocation:
        unexpected = set(changes) - ALLOCATION_FIELDS
        if unexpected:
            raise ValueError(f"not updatable: {sorted(unexpected)}")
        allocation = self._allocations.get(user_id, allocation_id, lock=True)
        if allocation is None:
            raise not_found("Savings allocation")
        self._active_goal(user_id, allocation.goal_id)
        account_id = changes.get("source_account_id")
        if account_id is not None and account_id != allocation.source_account_id:
            self._refs.active_account(user_id, account_id)
        updated = self._allocations.update(user_id, allocation_id, changes)
        if updated is None:  # pragma: no cover - the row is locked above
            raise not_found("Savings allocation")
        return updated

    def _active_goal(self, user_id: UUID, goal_id: UUID) -> SavingsGoal:
        goal = self._goals.get(user_id, goal_id, lock=True)
        if goal is None:
            raise not_found("Savings goal")
        if goal.is_archived:
            raise goal_archived()
        return goal
