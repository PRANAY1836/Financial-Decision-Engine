"""Request/response models for account-to-account transfers (Milestone 4)."""

from __future__ import annotations

from datetime import date
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, field_validator, model_validator

from app.api.v1.schemas.common import UtcDateTime
from app.api.v1.schemas.money import PositiveInrAmount
from app.api.v1.schemas.transactions import Note, TxnDate
from app.services.transfers import TransferView

TransferStatus = Literal["POSTED", "VOIDED"]


class TransferCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    from_account_id: UUID
    to_account_id: UUID
    amount_inr: PositiveInrAmount
    transfer_date: TxnDate
    transfer_time_at: AwareDatetime | None = None
    note: Note | None = None

    @field_validator("note")
    @classmethod
    def _blank_note_is_null(cls, value: str | None) -> str | None:
        return value or None

    @model_validator(mode="after")
    def _distinct_accounts(self) -> TransferCreate:
        if self.from_account_id == self.to_account_id:
            raise ValueError("from_account_id and to_account_id must be different accounts")
        return self


class TransferResponse(BaseModel):
    id: UUID
    from_account_id: UUID
    to_account_id: UUID
    amount_inr: PositiveInrAmount
    transfer_date: date
    transfer_time_at: UtcDateTime | None
    note: str | None
    status: TransferStatus
    voided_at: UtcDateTime | None
    out_transaction_id: UUID | None
    in_transaction_id: UUID | None
    created_at: UtcDateTime
    updated_at: UtcDateTime

    @classmethod
    def from_view(cls, view: TransferView) -> TransferResponse:
        transfer = view.transfer
        return cls(
            id=transfer.id,
            from_account_id=transfer.from_account_id,
            to_account_id=transfer.to_account_id,
            amount_inr=transfer.amount_inr,
            transfer_date=transfer.transfer_date,
            transfer_time_at=transfer.transfer_time_at,
            note=transfer.note,
            status=transfer.status,  # type: ignore[arg-type]  # DB CHECK
            voided_at=transfer.voided_at,
            out_transaction_id=view.out_leg.id if view.out_leg is not None else None,
            in_transaction_id=view.in_leg.id if view.in_leg is not None else None,
            created_at=transfer.created_at,
            updated_at=transfer.updated_at,
        )
