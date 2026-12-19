"""Request/response models for snapshot transaction decisions (Milestone 4, ADR-0001)."""

from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints, field_validator

from app.api.v1.schemas.common import UtcDateTime

Decision = Literal["INCLUDED_IN_SNAPSHOT", "EXCLUDED_FROM_SNAPSHOT"]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]


class DecisionUpsert(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Decision
    reason: Reason | None = None

    @field_validator("reason")
    @classmethod
    def _blank_reason_is_null(cls, value: str | None) -> str | None:
        return value or None


class DecisionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    account_id: UUID
    snapshot_id: UUID
    transaction_id: UUID
    decision: Decision
    reason: str | None
    created_at: UtcDateTime
    updated_at: UtcDateTime
