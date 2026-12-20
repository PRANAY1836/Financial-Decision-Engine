"""Request/response models for recurring rules and scheduled occurrences (Milestone 5)."""

from __future__ import annotations

from datetime import date
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from app.api.v1.schemas.common import UtcDateTime
from app.api.v1.schemas.money import PositiveInrAmount
from app.api.v1.schemas.transactions import Note, Title, TransactionResponse, TxnDate

RuleType = Literal["EXPENSE", "INCOME"]
OccurrenceType = Literal["EXPENSE", "INCOME"]
Certainty = Literal["CONFIRMED", "ESTIMATED"]
Cadence = Literal["WEEKLY", "BIWEEKLY", "MONTHLY", "QUARTERLY", "YEARLY"]
OccurrenceStatus = Literal["PENDING", "SKIPPED", "SETTLED_WITH_TXN", "SETTLED_MANUAL_NO_TXN"]
MatchBand = Literal["HIGH", "MEDIUM", "LOW"]

_NON_NULLABLE_RULE_UPDATES = (
    "account_id",
    "title",
    "amount_inr",
    "cadence",
    "anchor_date",
    "is_active",
)


def _blank_is_none(value: str | None) -> str | None:
    if value is None:
        return None
    return value.strip() or None


def _check_certainty(kind: str, certainty: str | None) -> None:
    if kind == "INCOME" and certainty is None:
        raise ValueError("certainty (CONFIRMED or ESTIMATED) is required for INCOME")
    if kind == "EXPENSE" and certainty is not None:
        raise ValueError("certainty must be null for EXPENSE")


class RecurringRuleCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account_id: UUID
    title: Title
    rule_type: RuleType
    amount_inr: PositiveInrAmount
    cadence: Cadence
    anchor_date: TxnDate
    category_id: UUID | None = None
    certainty: Certainty | None = None
    end_date: TxnDate | None = None
    note: Note | None = None

    _note = field_validator("note")(_blank_is_none)

    @model_validator(mode="after")
    def _validate(self) -> RecurringRuleCreate:
        _check_certainty(self.rule_type, self.certainty)
        if self.end_date is not None and self.end_date < self.anchor_date:
            raise ValueError("end_date must be on or after anchor_date")
        return self


class RecurringRuleUpdate(BaseModel):
    """PATCH body. ``rule_type`` is fixed; ``category_id``, ``end_date``, ``note`` may be null."""

    model_config = ConfigDict(extra="forbid")

    account_id: UUID | None = None
    category_id: UUID | None = None
    title: Title | None = None
    amount_inr: PositiveInrAmount | None = None
    certainty: Certainty | None = None
    cadence: Cadence | None = None
    anchor_date: TxnDate | None = None
    end_date: TxnDate | None = None
    is_active: bool | None = None
    note: Note | None = None

    _note = field_validator("note")(_blank_is_none)

    @model_validator(mode="after")
    def _validate_presence(self) -> RecurringRuleUpdate:
        if not self.model_fields_set:
            raise ValueError("at least one updatable field is required")
        for name in _NON_NULLABLE_RULE_UPDATES:
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self

    def changes(self) -> dict[str, Any]:
        return {name: getattr(self, name) for name in sorted(self.model_fields_set)}


class MaterializationSummary(BaseModel):
    created: int
    updated: int
    skipped: int


class RecurringRuleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    account_id: UUID
    category_id: UUID | None
    title: str
    rule_type: RuleType
    amount_inr: PositiveInrAmount
    certainty: Certainty | None
    cadence: Cadence
    anchor_date: date
    end_date: date | None
    is_active: bool
    note: str | None
    created_at: UtcDateTime
    updated_at: UtcDateTime


class RecurringRuleWriteResponse(RecurringRuleResponse):
    """POST/PATCH response: the rule plus what materialization changed."""

    materialized: MaterializationSummary


class OccurrenceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account_id: UUID
    title: Title
    occurrence_type: OccurrenceType
    expected_date: TxnDate
    expected_amount_inr: PositiveInrAmount
    category_id: UUID | None = None
    certainty: Certainty | None = None

    @model_validator(mode="after")
    def _validate(self) -> OccurrenceCreate:
        _check_certainty(self.occurrence_type, self.certainty)
        return self


class SettleWithTransaction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    transaction_id: UUID


class SettleManual(BaseModel):
    """``settlement_timezone`` is captured by the server and cannot be sent."""

    model_config = ConfigDict(extra="forbid")

    settled_date: TxnDate
    settled_amount_inr: PositiveInrAmount
    settlement_note: Note | None = None

    _note = field_validator("settlement_note")(_blank_is_none)


class SkipRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    settlement_note: Note | None = None

    _note = field_validator("settlement_note")(_blank_is_none)


class OccurrenceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    rule_id: UUID | None
    account_id: UUID
    category_id: UUID | None
    title: str
    occurrence_type: OccurrenceType
    expected_date: date
    expected_amount_inr: PositiveInrAmount
    certainty: Certainty | None
    status: OccurrenceStatus
    matched_transaction_id: UUID | None
    settled_date: date | None
    settled_amount_inr: PositiveInrAmount | None
    settlement_timezone: str | None
    settled_at: UtcDateTime | None
    settlement_note: str | None
    is_overdue: bool = False
    created_at: UtcDateTime
    updated_at: UtcDateTime

    @classmethod
    def build(cls, occurrence: object, *, today: date) -> OccurrenceResponse:
        response = cls.model_validate(occurrence)
        response.is_overdue = response.status == "PENDING" and response.expected_date < today
        return response


class ScoreBreakdown(BaseModel):
    amount: int
    date: int
    account: int
    category_title: int


class MatchCandidateResponse(BaseModel):
    transaction: TransactionResponse
    score: int
    band: MatchBand
    breakdown: ScoreBreakdown
    date_distance_days: int
    amount_difference_inr: str
