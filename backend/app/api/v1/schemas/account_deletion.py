"""Request and response models for ``/api/v1/me/deletion`` (Milestone 11).

Only client-safe fields are exposed: never ``last_error``,
``operator_reason`` or the worker lease. Timestamps are UTC (``...Z``).
"""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.api.v1.schemas.common import UtcDateTime

DeletionStatus = Literal["PENDING_AUTH_DELETION", "AUTH_DELETED", "FAILED", "COMPLETED"]


class DeletionRequestCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirm_phrase: Literal["DELETE"] = Field(
        description='Must be exactly "DELETE" (case-sensitive) to confirm permanent deletion.'
    )


class DeletionRequestView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    status: DeletionStatus
    requested_at: UtcDateTime
    auth_deleted_at: UtcDateTime | None
    completed_at: UtcDateTime | None
    failed_at: UtcDateTime | None
    failure_stage: Literal["AUTH_DELETE", "DB_PURGE"] | None
    attempt_count: int


class DeletionStatusResponse(BaseModel):
    deletion_request: DeletionRequestView | None
