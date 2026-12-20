"""Financial Early Warning Alerts (Milestone 9): explainable, deterministic, computed on read.

``GET /api/v1/alerts`` is read-only and stores nothing. It depends on
``ActiveProfile`` (401 / 403 ACCOUNT_DELETION_IN_PROGRESS) and reads
everything in one RLS-bound transaction. ``horizon_days`` and
``income_certainty`` fall back to the profile; ``severity`` and ``category``
filter the returned list while ``summary`` still counts every alert. Unknown
parameters, ``horizon_days`` outside 1..365 and an unknown
``income_certainty``, ``severity`` or ``category`` are 422 VALIDATION_ERROR.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import ActiveProfile, CurrentUser, RlsSession
from app.api.v1.schemas.alerts import AlertsQuery, AlertsResponse
from app.services.alerts import AlertsService

router = APIRouter(prefix="/alerts", tags=["alerts"])

_ERRORS: dict[int | str, dict[str, str]] = {
    401: {"description": "Missing or invalid bearer token (standard error envelope)"},
    403: {"description": "ACCOUNT_DELETION_IN_PROGRESS (standard error envelope)"},
    422: {"description": "VALIDATION_ERROR (standard error envelope)"},
}


@router.get("", response_model=AlertsResponse, responses=_ERRORS)
def get_alerts(
    query: Annotated[AlertsQuery, Query()],
    user: CurrentUser,
    session: RlsSession,
    profile: ActiveProfile,
) -> AlertsResponse:
    result = AlertsService(session).report(user.user_id, profile, query.to_request())
    return AlertsResponse.from_result(result, severity=query.severity, category=query.category)
