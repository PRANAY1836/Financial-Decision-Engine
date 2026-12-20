"""Data access for ``app.savings_goals`` and ``app.planned_savings_allocations``.

Insert, read and update only (never delete). Goal totals are computed in SQL
with exact ``NUMERIC`` sums over the goal's allocations by status. Allocation
lists follow ``ix_planned_savings_allocations_user_id_allocation_date``:
``allocation_date ASC, id ASC``.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import and_, func, insert, literal, select, update
from sqlalchemy.orm import Session

from app.models.planned_savings_allocation import PlannedSavingsAllocation
from app.models.savings_goal import SavingsGoal


@dataclass(frozen=True, slots=True)
class GoalTotalsRow:
    goal: SavingsGoal
    planned_total_inr: Decimal
    completed_total_inr: Decimal


def _status_total(status: str) -> Any:
    amount = PlannedSavingsAllocation.amount_inr
    return func.coalesce(
        func.sum(amount).filter(PlannedSavingsAllocation.status == status),
        literal(Decimal("0.00")),
    )


class SavingsGoalRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def create(self, user_id: UUID, values: dict[str, Any]) -> SavingsGoal:
        statement = insert(SavingsGoal).values(user_id=user_id, **values).returning(SavingsGoal)
        return self._session.execute(statement).scalar_one()

    def get(self, user_id: UUID, goal_id: UUID, *, lock: bool = False) -> SavingsGoal | None:
        statement = select(SavingsGoal).where(
            SavingsGoal.user_id == user_id, SavingsGoal.id == goal_id
        )
        if lock:
            # FOR SHARE: blocks a concurrent archive while an allocation is written.
            statement = statement.with_for_update(read=True)
        return self._session.execute(
            statement.execution_options(populate_existing=True)
        ).scalar_one_or_none()

    def with_totals(
        self, user_id: UUID, *, goal_id: UUID | None = None, include_archived: bool = True
    ) -> list[GoalTotalsRow]:
        statement = (
            select(SavingsGoal, _status_total("PLANNED"), _status_total("COMPLETED"))
            .outerjoin(
                PlannedSavingsAllocation,
                and_(
                    PlannedSavingsAllocation.user_id == SavingsGoal.user_id,
                    PlannedSavingsAllocation.goal_id == SavingsGoal.id,
                ),
            )
            .where(SavingsGoal.user_id == user_id)
            .group_by(SavingsGoal.id)
            .order_by(SavingsGoal.is_archived, func.lower(SavingsGoal.name), SavingsGoal.id)
        )
        if goal_id is not None:
            statement = statement.where(SavingsGoal.id == goal_id)
        if not include_archived:
            statement = statement.where(SavingsGoal.is_archived.is_(False))
        rows = self._session.execute(statement.execution_options(populate_existing=True))
        return [
            GoalTotalsRow(goal, Decimal(planned), Decimal(completed))
            for goal, planned, completed in rows
        ]

    def update(self, user_id: UUID, goal_id: UUID, values: dict[str, Any]) -> SavingsGoal | None:
        statement = (
            update(SavingsGoal)
            .where(SavingsGoal.user_id == user_id, SavingsGoal.id == goal_id)
            .values(**values, updated_at=func.now())
            .returning(SavingsGoal)
            .execution_options(synchronize_session=False, populate_existing=True)
        )
        return self._session.execute(statement).scalar_one_or_none()


class AllocationRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def create(self, user_id: UUID, values: dict[str, Any]) -> PlannedSavingsAllocation:
        statement = (
            insert(PlannedSavingsAllocation)
            .values(user_id=user_id, **values)
            .returning(PlannedSavingsAllocation)
        )
        return self._session.execute(statement).scalar_one()

    def get(
        self, user_id: UUID, allocation_id: UUID, *, lock: bool = False
    ) -> PlannedSavingsAllocation | None:
        statement = select(PlannedSavingsAllocation).where(
            PlannedSavingsAllocation.user_id == user_id,
            PlannedSavingsAllocation.id == allocation_id,
        )
        if lock:
            statement = statement.with_for_update()
        return self._session.execute(
            statement.execution_options(populate_existing=True)
        ).scalar_one_or_none()

    def list_for_goal(self, user_id: UUID, goal_id: UUID) -> list[PlannedSavingsAllocation]:
        statement = (
            select(PlannedSavingsAllocation)
            .where(
                PlannedSavingsAllocation.user_id == user_id,
                PlannedSavingsAllocation.goal_id == goal_id,
            )
            .order_by(PlannedSavingsAllocation.allocation_date, PlannedSavingsAllocation.id)
        )
        return list(self._session.execute(statement).scalars())

    def update(
        self, user_id: UUID, allocation_id: UUID, values: dict[str, Any]
    ) -> PlannedSavingsAllocation | None:
        statement = (
            update(PlannedSavingsAllocation)
            .where(
                PlannedSavingsAllocation.user_id == user_id,
                PlannedSavingsAllocation.id == allocation_id,
            )
            .values(**values, updated_at=func.now())
            .returning(PlannedSavingsAllocation)
            .execution_options(synchronize_session=False, populate_existing=True)
        )
        return self._session.execute(statement).scalar_one_or_none()
