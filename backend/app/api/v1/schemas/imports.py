"""Request/response models for the two-step CSV import (Milestone 6).

The preview request body is the raw file (``Content-Type: text/csv``), not
JSON; ``account_id`` and ``filename`` are query parameters (see
``docs/API_CONTRACTS.md``).
"""

from __future__ import annotations

from datetime import date
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.api.v1.schemas.common import UtcDateTime
from app.api.v1.schemas.money import PositiveInrAmount
from app.domain.csv_import import MAX_DATA_ROWS
from app.services.csv_imports import BatchView

BatchStatus = Literal["PREVIEWED", "COMMITTED", "FAILED"]
RowStatus = Literal["VALID", "DUPLICATE", "ERROR", "IMPORTED", "SKIPPED"]
ParsedTxnType = Literal["EXPENSE", "INCOME", "REFUND"]


class CommitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    skip_row_ids: list[UUID] = Field(default_factory=list, max_length=MAX_DATA_ROWS)


class ImportBatchResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    account_id: UUID
    filename: str
    file_sha256: str
    status: BatchStatus
    total_rows: int
    valid_rows: int
    duplicate_rows: int
    error_rows: int
    imported_rows: int
    committed_at: UtcDateTime | None
    created_at: UtcDateTime
    updated_at: UtcDateTime


class ImportRowResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    row_number: int
    row_fingerprint: str
    status: RowStatus
    parsed_txn_date: date | None
    parsed_txn_type: ParsedTxnType | None
    parsed_amount_inr: PositiveInrAmount | None
    parsed_merchant_or_title: str | None
    parsed_category_id: UUID | None
    error_message: str | None
    created_transaction_id: UUID | None


class ImportBatchDetailResponse(ImportBatchResponse):
    rows: list[ImportRowResponse]

    @classmethod
    def from_view(cls, view: BatchView) -> ImportBatchDetailResponse:
        base = ImportBatchResponse.model_validate(view.batch)
        return cls(
            **base.model_dump(),
            rows=[ImportRowResponse.model_validate(row) for row in view.rows],
        )
