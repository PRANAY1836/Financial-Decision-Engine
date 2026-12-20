"""Request/response models for savings goals and planned allocations (Milestone 6)."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints, field_validator, model_validator

from app.api.v1.schemas.budgets import format_percent
from app.api.v1.schemas.common import UtcDateTime
from app.api.v1.schemas.money import NonNegativeInrAmount, PositiveInrAmount
from app.api.v1.schemas.transactions import Note, TxnDate
from app.services.savings import GoalSummary

GoalName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
AllocationMode = Literal["EARMARK"]
AllocationStatus = Literal["PLANNED", "COMPLETED", "SKIPPED"]

_NON_NULLABLE_GOAL_UPDATES = ("name", "target_amount_inr", "is_archived")
_NON_NULLABLE_ALLOCATION_UPDATES = ("allocation_date", "amount_inr", "status")


def _blank_is_none(value: str | None) -> str | None:
    return value or None


def _require_changes(model: BaseModel, non_nullable: tuple[str, ...]) -> None:
    """Shared PATCH rules: at least one field, and no null for a NOT NULL column."""
    if not model.model_fields_set:
        raise ValueError("at least one updatable field is required")
    for name in non_nullable:
        if name in model.model_fields_set and getattr(model, name) is None:
            raise ValueError(f"{name} cannot be null")


class SavingsGoalCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: GoalName
    target_amount_inr: PositiveInrAmount
    target_date: TxnDate | None = None
    dedicated_account_id: UUID | None = None
    note: Note | None = None

    _note = field_validator("note")(_blank_is_none)


class SavingsGoalUpdate(BaseModel):
    """PATCH body. ``target_date``, ``dedicated_account_id`` and ``note`` may be null."""

    model_config = ConfigDict(extra="forbid")

    name: GoalName | None = None
    target_amount_inr: PositiveInrAmount | None = None
    target_date: TxnDate | None = None
    dedicated_account_id: UUID | None = None
    is_archived: bool | None = None
    note: Note | None = None

    _note = field_validator("note")(_blank_is_none)

    @model_validator(mode="after")
    def _validate_presence(self) -> SavingsGoalUpdate:
        _require_changes(self, _NON_NULLABLE_GOAL_UPDATES)
        return self

    def changes(self) -> dict[str, Any]:
        return {name: getattr(self, name) for name in sorted(self.model_fields_set)}


class SavingsGoalResponse(BaseModel):
    id: UUID
    name: str
    target_amount_inr: PositiveInrAmount
    target_date: date | None
    dedicated_account_id: UUID | None
    is_archived: bool
    note: str | None
    planned_total_inr: NonNegativeInrAmount
    completed_total_inr: NonNegativeInrAmount
    earmarked_total_inr: NonNegativeInrAmount
    progress_pct: str
    created_at: UtcDateTime
    updated_at: UtcDateTime

    @classmethod
    def from_summary(cls, summary: GoalSummary) -> SavingsGoalResponse:
        goal = summary.goal
        return cls(
            id=goal.id,
            name=goal.name,
            target_amount_inr=goal.target_amount_inr,
            target_date=goal.target_date,
            dedicated_account_id=goal.dedicated_account_id,
            is_archived=goal.is_archived,
            note=goal.note,
            planned_total_inr=summary.planned_total_inr,
            completed_total_inr=summary.completed_total_inr,
            earmarked_total_inr=summary.earmarked_total_inr,
            progress_pct=format_percent(summary.progress_pct),
            created_at=goal.created_at,
            updated_at=goal.updated_at,
        )


class AllocationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    allocation_date: TxnDate
    amount_inr: PositiveInrAmount
    allocation_mode: AllocationMode = "EARMARK"
    source_account_id: UUID | None = None
    note: Note | None = None

    _note = field_validator("note")(_blank_is_none)


class AllocationUpdate(BaseModel):
    """PATCH body. ``source_account_id`` and ``note`` may be null."""

    model_config = ConfigDict(extra="forbid")

    allocation_date: TxnDate | None = None
    amount_inr: PositiveInrAmount | None = None
    source_account_id: UUID | None = None
    status: AllocationStatus | None = None
    note: Note | None = None

    _note = field_validator("note")(_blank_is_none)

    @model_validator(mode="after")
    def _validate_presence(self) -> AllocationUpdate:
        _require_changes(self, _NON_NULLABLE_ALLOCATION_UPDATES)
        return self

    def changes(self) -> dict[str, Any]:
        return {name: getattr(self, name) for name in sorted(self.model_fields_set)}


class AllocationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    goal_id: UUID
    source_account_id: UUID | None
    allocation_mode: AllocationMode
    allocation_date: date
    amount_inr: PositiveInrAmount
    status: AllocationStatus
    note: str | None
    created_at: UtcDateTime
    updated_at: UtcDateTime
