"""Safe-to-Spend: dual cash-flow curves and the horizon cliff (Milestone 7; ADR-0001-0006).

``GET /api/v1/sts`` is read-only. It depends on ``ActiveProfile`` (401 /
403 ACCOUNT_DELETION_IN_PROGRESS) and reads everything in one RLS-bound
transaction. Query parameters are optional and fall back to the profile;
unknown parameters, ``horizon_days`` outside 1..365, an unknown
``income_certainty`` or a negative / malformed ``safety_buffer_inr`` are
422 VALIDATION_ERROR.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import ActiveProfile, CurrentUser, RlsSession
from app.api.v1.schemas.sts import StsQuery, StsResponse
from app.services.sts import StsService

router = APIRouter(prefix="/sts", tags=["safe-to-spend"])

_ERRORS: dict[int | str, dict[str, str]] = {
    401: {"description": "Missing or invalid bearer token (standard error envelope)"},
    403: {"description": "ACCOUNT_DELETION_IN_PROGRESS (standard error envelope)"},
    422: {"description": "VALIDATION_ERROR (standard error envelope)"},
}


@router.get("", response_model=StsResponse, responses=_ERRORS)
def get_sts(
    query: Annotated[StsQuery, Query()],
    user: CurrentUser,
    session: RlsSession,
    profile: ActiveProfile,
) -> StsResponse:
    report = StsService(session).report(user.user_id, profile, query.to_request())
    return StsResponse.from_report(report)
