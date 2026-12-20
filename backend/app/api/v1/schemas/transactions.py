"""Request/response models for transactions (Milestone 4)."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.api.v1.schemas.common import UtcDateTime
from app.api.v1.schemas.money import PositiveInrAmount
from app.api.v1.schemas.snapshots import EARLIEST_SNAPSHOT_DATE, LATEST_SNAPSHOT_DATE

TxnType = Literal["EXPENSE", "INCOME", "REFUND", "TRANSFER_OUT", "TRANSFER_IN"]
# Created and edited directly; transfer legs come only from /transfers.
StandaloneTxnType = Literal["EXPENSE", "INCOME", "REFUND"]
Direction = Literal["DEBIT", "CREDIT"]
TxnStatus = Literal["POSTED", "PENDING", "VOIDED"]
EditableStatus = Literal["POSTED", "PENDING"]

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=280)]
VoidReason = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]
TxnDate = Annotated[date, Field(ge=EARLIEST_SNAPSHOT_DATE, le=LATEST_SNAPSHOT_DATE)]

_NON_NULLABLE_UPDATES = ("amount_inr", "txn_date", "merchant_or_title", "status")


def _blank_is_none(value: str | None) -> str | None:
    return value or None


class TransactionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account_id: UUID
    txn_type: StandaloneTxnType
    amount_inr: PositiveInrAmount
    txn_date: TxnDate
    merchant_or_title: Title
    category_id: UUID | None = None
    txn_time_at: AwareDatetime | None = None
    note: Note | None = None
    status: EditableStatus = "POSTED"

    _note = field_validator("note")(_blank_is_none)


class TransactionUpdate(BaseModel):
    """PATCH body: any editable field; ``category_id``, ``txn_time_at`` and ``note`` may be null."""

    model_config = ConfigDict(extra="forbid")

    amount_inr: PositiveInrAmount | None = None
    category_id: UUID | None = None
    txn_date: TxnDate | None = None
    txn_time_at: AwareDatetime | None = None
    merchant_or_title: Title | None = None
    note: Note | None = None
    status: EditableStatus | None = None

    _note = field_validator("note")(_blank_is_none)

    @model_validator(mode="after")
    def _validate_presence(self) -> TransactionUpdate:
        if not self.model_fields_set:
            raise ValueError("at least one updatable field is required")
        for name in _NON_NULLABLE_UPDATES:
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self

    def changes(self) -> dict[str, Any]:
        return {name: getattr(self, name) for name in sorted(self.model_fields_set)}


class VoidRequest(BaseModel):
    """Optional body for the void endpoints."""

    model_config = ConfigDict(extra="forbid")

    void_reason: VoidReason | None = None

    _reason = field_validator("void_reason")(_blank_is_none)


class TransactionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    account_id: UUID
    category_id: UUID | None
    transfer_id: UUID | None
    txn_type: TxnType
    direction: Direction
    amount_inr: PositiveInrAmount
    txn_date: date
    txn_time_at: UtcDateTime | None
    merchant_or_title: str
    note: str | None
    status: TxnStatus
    voided_at: UtcDateTime | None
    void_reason: str | None
    import_batch_id: UUID | None
    created_at: UtcDateTime
    updated_at: UtcDateTime
