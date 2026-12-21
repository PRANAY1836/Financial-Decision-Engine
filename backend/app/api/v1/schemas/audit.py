"""Request and response models for ``GET /api/v1/audit-events`` (Milestone 10).

``metadata`` is the event's flat object of sanitized facts, exactly as stored:
ids and dates as strings, amounts as two-decimal strings, counts as integers,
flags as booleans. Timestamps are UTC (``...Z``).
"""

from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.api.v1.schemas.common import UtcDateTime
from app.models.audit_event import AuditEvent

AuditEventType = Literal[
    "transaction.created",
    "transaction.voided",
    "transfer.created",
    "transfer.voided",
    "snapshot.created",
    "csv_import.committed",
    "occurrence.settled_with_txn",
    "occurrence.settled_manual",
    "occurrence.skipped",
    "savings_goal.created",
    "savings_goal.archived",
    "savings_allocation.created",
    "purchase_scenario.created",
    "purchase_scenario.archived",
]
AuditEntityType = Literal[
    "balance_snapshot",
    "csv_import_batch",
    "purchase_scenario",
    "savings_allocation",
    "savings_goal",
    "scheduled_occurrence",
    "transaction",
    "transfer",
]


class AuditEventsQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_type: AuditEventType | None = None
    entity_type: AuditEntityType | None = None
    limit: int = Field(default=50, ge=1, le=100)
    offset: int = Field(default=0, ge=0, le=1_000_000)


class AuditEventResponse(BaseModel):
    id: UUID
    event_type: str
    entity_type: str
    entity_id: UUID | None
    request_id: str | None
    idempotency_key: str | None
    metadata: dict[str, Any]
    created_at: UtcDateTime

    @classmethod
    def from_row(cls, row: AuditEvent) -> AuditEventResponse:
        return cls(
            id=row.id,
            event_type=row.event_type,
            entity_type=row.entity_type,
            entity_id=row.entity_id,
            request_id=row.request_id,
            idempotency_key=row.idempotency_key,
            metadata=row.event_metadata,
            created_at=row.created_at,
        )


class AuditEventsPage(BaseModel):
    items: list[AuditEventResponse]
    total_count: int
    limit: int
    offset: int
