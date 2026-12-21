"""Append-only audit events (Milestone 10): read-only listing.

``GET /api/v1/audit-events`` depends on ``ActiveProfile`` (401 / 403
ACCOUNT_DELETION_IN_PROGRESS) and reads in one RLS-bound transaction, so a
user only ever sees their own events. Newest first (``created_at DESC, id
DESC``) with optional ``event_type`` and ``entity_type`` filters, ``limit``
1..100 (default 50) and ``offset`` >= 0 (default 0). Unknown parameters and
out-of-range values are 422 VALIDATION_ERROR.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import ActiveProfile, CurrentUser, RlsSession
from app.api.v1.schemas.audit import AuditEventResponse, AuditEventsPage, AuditEventsQuery
from app.services.audit import AuditService

router = APIRouter(prefix="/audit-events", tags=["audit-events"])

_ERRORS: dict[int | str, dict[str, str]] = {
    401: {"description": "Missing or invalid bearer token (standard error envelope)"},
    403: {"description": "ACCOUNT_DELETION_IN_PROGRESS (standard error envelope)"},
    422: {"description": "VALIDATION_ERROR (standard error envelope)"},
}


@router.get("", response_model=AuditEventsPage, responses=_ERRORS)
def list_audit_events(
    query: Annotated[AuditEventsQuery, Query()],
    user: CurrentUser,
    session: RlsSession,
    _active: ActiveProfile,
) -> AuditEventsPage:
    rows, total = AuditService(session).list_for_user(
        user.user_id,
        event_type=query.event_type,
        entity_type=query.entity_type,
        limit=query.limit,
        offset=query.offset,
    )
    return AuditEventsPage(
        items=[AuditEventResponse.from_row(row) for row in rows],
        total_count=total,
        limit=query.limit,
        offset=query.offset,
    )
