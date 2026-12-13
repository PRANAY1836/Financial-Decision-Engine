"""Request/response models for balance snapshots."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal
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
from app.api.v1.schemas.money import InrAmount
from app.api.v1.schemas.profile import iana_timezones

BoundaryMode = Literal["START_OF_DAY", "AS_OF_TIMESTAMP", "END_OF_DAY"]
BalanceBasis = Literal["AVAILABLE", "LEDGER"]
FreshnessStatus = Literal["FRESH", "WARNING", "CRITICAL", "MISSING"]

# Sanity bounds; the real upper bound is the "not in the future" rule.
EARLIEST_SNAPSHOT_DATE = date(2000, 1, 1)
LATEST_SNAPSHOT_DATE = date(2999, 12, 31)

Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=280)]


class SnapshotCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    balance_inr: InrAmount
    balance_basis: BalanceBasis = "AVAILABLE"
    boundary_mode: BoundaryMode
    snapshot_date: date = Field(ge=EARLIEST_SNAPSHOT_DATE, le=LATEST_SNAPSHOT_DATE)
    snapshot_time_at: AwareDatetime | None = None
    snapshot_timezone: str | None = Field(default=None, max_length=64)
    note: Note | None = None

    @field_validator("snapshot_timezone")
    @classmethod
    def _validate_timezone(cls, value: str | None) -> str | None:
        if value is not None and value not in iana_timezones():
            raise ValueError("must be a valid IANA timezone such as 'Asia/Kolkata'")
        return value

    @field_validator("note")
    @classmethod
    def _blank_note_is_null(cls, value: str | None) -> str | None:
        return value or None

    @model_validator(mode="after")
    def _validate_time_coupling(self) -> SnapshotCreate:
        if self.boundary_mode == "AS_OF_TIMESTAMP" and self.snapshot_time_at is None:
            raise ValueError("snapshot_time_at is required when boundary_mode is AS_OF_TIMESTAMP")
        if self.boundary_mode != "AS_OF_TIMESTAMP" and self.snapshot_time_at is not None:
            raise ValueError(
                "snapshot_time_at is only allowed when boundary_mode is AS_OF_TIMESTAMP"
            )
        return self


class SnapshotResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    account_id: UUID
    balance_inr: InrAmount
    balance_basis: BalanceBasis
    boundary_mode: BoundaryMode
    cutoff_rank: int
    snapshot_date: date
    snapshot_time_at: UtcDateTime | None
    snapshot_timezone: str
    normalized_effective_at: UtcDateTime
    note: str | None
    created_at: UtcDateTime
