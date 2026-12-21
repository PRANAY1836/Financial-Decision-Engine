"""POST/GET /api/v1/me/deletion: request account deletion and follow its status.

Neither route depends on ``ActiveProfile``: the status check must keep working
while the account is locked (``403 ACCOUNT_DELETION_IN_PROGRESS`` everywhere
else), and the request itself answers ``409`` when one is already active.
"""

from __future__ import annotations

from fastapi import APIRouter, status

from app.api.deps import CurrentUser, RlsSession
from app.api.v1.schemas.account_deletion import (
    DeletionRequestCreate,
    DeletionRequestView,
    DeletionStatusResponse,
)
from app.services.account_deletion import AccountDeletionService

router = APIRouter(tags=["account deletion"])

_ERRORS: dict[int | str, dict[str, str]] = {
    401: {"description": "Missing or invalid bearer token (standard error envelope)"},
}


@router.post(
    "/me/deletion",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=DeletionStatusResponse,
    responses={
        **_ERRORS,
        403: {"description": "ACCOUNT_DELETION_IN_PROGRESS: the account is already deleted"},
        409: {"description": "DELETION_ALREADY_REQUESTED (standard error envelope)"},
        422: {"description": "Validation error: confirm_phrase must be exactly DELETE"},
    },
)
def request_deletion(
    _body: DeletionRequestCreate, user: CurrentUser, session: RlsSession
) -> DeletionStatusResponse:
    created = AccountDeletionService(session).request(user.user_id)
    return DeletionStatusResponse(deletion_request=DeletionRequestView.model_validate(created))


@router.get("/me/deletion", response_model=DeletionStatusResponse, responses=_ERRORS)
def read_deletion_status(user: CurrentUser, session: RlsSession) -> DeletionStatusResponse:
    latest = AccountDeletionService(session).status(user.user_id)
    return DeletionStatusResponse(
        deletion_request=None if latest is None else DeletionRequestView.model_validate(latest)
    )
