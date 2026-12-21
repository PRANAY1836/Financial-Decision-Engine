"""Append-only audit events (Milestone 10, ADR-0009).

An event is written with :meth:`AuditService.record` on the caller's session,
inside the same transaction as the state change it describes: if that
transaction rolls back, the event goes with it, and an event exists only for a
change that was committed.

Every event type has a fixed entity type and a fixed set of metadata keys
(:data:`EVENT_CATALOGUE`). Metadata is a flat object of sanitized facts only:
ids, amounts (two-decimal strings), dates, counts, booleans and short status
codes. Unknown keys, nested values, long strings and any other type are
refused, so free text (CSV rows, titles, notes), tokens and secrets can never
be stored. ``request_id`` comes from the request context (truncated to the
column's 64 characters); ``idempotency_key`` is the request's key, if any.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Final
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.logging import request_id_ctx
from app.models.audit_event import AuditEvent
from app.repositories.audit_events import AuditEventRepository

MAX_TEXT_VALUE = 64
REQUEST_ID_MAX = 64

MetadataValue = UUID | Decimal | date | int | bool | str | None
JsonScalar = str | int | bool | None


@dataclass(frozen=True, slots=True)
class EventSpec:
    entity_type: str
    metadata_keys: frozenset[str]


def _spec(entity_type: str, *keys: str) -> EventSpec:
    return EventSpec(entity_type, frozenset(keys))


EVENT_CATALOGUE: Final[Mapping[str, EventSpec]] = {
    "transaction.created": _spec(
        "transaction", "account_id", "category_id", "txn_type", "status", "amount_inr", "txn_date"
    ),
    "transaction.voided": _spec(
        "transaction", "account_id", "txn_type", "amount_inr", "txn_date", "status_to"
    ),
    "transfer.created": _spec(
        "transfer", "from_account_id", "to_account_id", "amount_inr", "transfer_date"
    ),
    "transfer.voided": _spec(
        "transfer", "from_account_id", "to_account_id", "amount_inr", "transfer_date", "status_to"
    ),
    "snapshot.created": _spec(
        "balance_snapshot", "account_id", "balance_inr", "boundary_mode", "snapshot_date"
    ),
    "csv_import.committed": _spec(
        "csv_import_batch",
        "account_id",
        "total_rows",
        "imported_rows",
        "duplicate_rows",
        "error_rows",
        "skipped_rows",
        "status_to",
    ),
    "occurrence.settled_with_txn": _spec(
        "scheduled_occurrence",
        "account_id",
        "transaction_id",
        "expected_amount_inr",
        "status_from",
        "status_to",
    ),
    "occurrence.settled_manual": _spec(
        "scheduled_occurrence",
        "account_id",
        "expected_amount_inr",
        "settled_amount_inr",
        "settled_date",
        "status_from",
        "status_to",
    ),
    "occurrence.skipped": _spec(
        "scheduled_occurrence", "account_id", "expected_amount_inr", "status_from", "status_to"
    ),
    "savings_goal.created": _spec(
        "savings_goal", "target_amount_inr", "target_date", "dedicated_account_id"
    ),
    "savings_goal.archived": _spec("savings_goal", "is_archived_from", "is_archived_to"),
    "savings_allocation.created": _spec(
        "savings_allocation",
        "goal_id",
        "source_account_id",
        "allocation_mode",
        "amount_inr",
        "allocation_date",
        "status",
    ),
    "purchase_scenario.created": _spec(
        "purchase_scenario", "purchase_amount_inr", "target_date", "horizon_days", "emi_mode"
    ),
    "purchase_scenario.archived": _spec("purchase_scenario", "is_archived_from", "is_archived_to"),
}
EVENT_TYPES: Final = tuple(EVENT_CATALOGUE)
ENTITY_TYPES: Final = tuple(sorted({spec.entity_type for spec in EVENT_CATALOGUE.values()}))


def sanitize_value(key: str, value: MetadataValue) -> JsonScalar:
    """One metadata value as a JSON scalar; anything that is not a plain fact is refused."""
    if value is None or isinstance(value, bool | int):
        return value
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError(f"audit metadata {key!r}: not a finite amount")
        quantized = value.quantize(Decimal("0.01"))
        return f"{abs(quantized) if quantized.is_zero() else quantized:.2f}"
    if isinstance(value, datetime):
        raise TypeError(f"audit metadata {key!r}: timestamps are not recorded")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str) and len(value) <= MAX_TEXT_VALUE and value.isprintable():
        return value
    raise TypeError(f"audit metadata {key!r}: unsupported value")


def sanitize_metadata(
    event_type: str, metadata: Mapping[str, MetadataValue]
) -> dict[str, JsonScalar]:
    spec = EVENT_CATALOGUE.get(event_type)
    if spec is None:
        raise ValueError(f"unknown audit event type {event_type!r}")
    unknown = set(metadata) - spec.metadata_keys
    if unknown:
        raise ValueError(f"audit metadata keys not allowed for {event_type}: {sorted(unknown)}")
    return {key: sanitize_value(key, value) for key, value in sorted(metadata.items())}


def current_request_id() -> str | None:
    request_id = request_id_ctx.get()
    return request_id[:REQUEST_ID_MAX] if request_id else None


class AuditService:
    def __init__(self, session: Session) -> None:
        self._events = AuditEventRepository(session)

    def record(
        self,
        user_id: UUID,
        event_type: str,
        entity_id: UUID | None,
        metadata: Mapping[str, MetadataValue],
        *,
        idempotency_key: str | None = None,
    ) -> UUID:
        """Append one event in the caller's transaction; returns its id."""
        clean = sanitize_metadata(event_type, metadata)
        return self._events.insert(
            user_id,
            {
                "event_type": event_type,
                "entity_type": EVENT_CATALOGUE[event_type].entity_type,
                "entity_id": entity_id,
                "request_id": current_request_id(),
                "idempotency_key": idempotency_key,
                "event_metadata": clean,
            },
        )

    def list_for_user(
        self,
        user_id: UUID,
        *,
        event_type: str | None = None,
        entity_type: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[AuditEvent], int]:
        """Newest first (``created_at DESC, id DESC``) with the total before paging."""
        return self._events.list_for_user(
            user_id, event_type=event_type, entity_type=entity_type, limit=limit, offset=offset
        )
