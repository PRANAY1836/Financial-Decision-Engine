"""Account deletion requests, API side (Milestone 11; ADR-0009 Step 0).

The API only records the request; the deletion worker performs the three
steps (claim, Supabase Auth delete, database purge) with its own role. Once a
request exists the account is locked: every protected route answers
``403 ACCOUNT_DELETION_IN_PROGRESS`` except ``GET /api/v1/me/deletion``.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.db.errors import is_unique_violation
from app.models.account_deletion_request import AccountDeletionRequest
from app.repositories.account_deletion_requests import AccountDeletionRequestRepository
from app.repositories.user_profiles import UserProfileRepository
from app.services.profiles import account_deletion_in_progress

DELETION_ALREADY_REQUESTED = "DELETION_ALREADY_REQUESTED"
ACTIVE_REQUEST_INDEX = "uq_account_deletion_requests_active_user"
CONFIRM_PHRASE = "DELETE"


def deletion_already_requested() -> AppError:
    return AppError(
        status_code=409,
        code=DELETION_ALREADY_REQUESTED,
        message="Account deletion has already been requested for this account.",
    )


class AccountDeletionService:
    def __init__(self, session: Session) -> None:
        self._session = session
        self._requests = AccountDeletionRequestRepository(session)
        self._profiles = UserProfileRepository(session)

    def status(self, user_id: UUID) -> AccountDeletionRequest | None:
        return self._requests.latest(user_id)

    def request(self, user_id: UUID) -> AccountDeletionRequest:
        latest = self._requests.latest(user_id)
        if latest is not None:
            if latest.status == "COMPLETED":
                raise account_deletion_in_progress()
            raise deletion_already_requested()
        try:
            with self._session.begin_nested():
                created = self._requests.create(user_id)
        except IntegrityError as exc:  # a concurrent request won the race
            if is_unique_violation(exc, ACTIVE_REQUEST_INDEX):
                raise deletion_already_requested() from None
            raise
        # Keep the M2 profile flag in step (the profile may not exist yet).
        self._profiles.update(user_id, {"deletion_requested_at": func.now()})
        return created
