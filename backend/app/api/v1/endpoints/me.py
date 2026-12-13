"""GET/PATCH /api/v1/me: the caller's profile and planning defaults."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.deps import ActiveProfile, CurrentUser, RlsSession
from app.api.v1.schemas.profile import ProfileResponse, ProfileUpdate
from app.services.profiles import ProfileService

router = APIRouter(tags=["profile"])

_ERRORS: dict[int | str, dict[str, str]] = {
    401: {"description": "Missing or invalid bearer token (standard error envelope)"},
    403: {"description": "ACCOUNT_DELETION_IN_PROGRESS (standard error envelope)"},
}


@router.get("/me", response_model=ProfileResponse, responses=_ERRORS)
def read_me(profile: ActiveProfile) -> ProfileResponse:
    return ProfileResponse.model_validate(profile)


@router.patch(
    "/me",
    response_model=ProfileResponse,
    responses={**_ERRORS, 422: {"description": "Validation error (standard error envelope)"}},
)
def update_me(
    body: ProfileUpdate,
    user: CurrentUser,
    session: RlsSession,
    _active: ActiveProfile,
) -> ProfileResponse:
    profile = ProfileService(session).update_profile(user.user_id, body.changes())
    return ProfileResponse.model_validate(profile)
