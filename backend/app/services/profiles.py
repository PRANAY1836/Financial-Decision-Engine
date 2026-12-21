"""Profile use cases: provisioning, deletion lockout and settings updates."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models.user_profile import UserProfile
from app.repositories.account_deletion_requests import AccountDeletionRequestRepository
from app.repositories.user_profiles import UserProfileRepository

ACCOUNT_DELETION_IN_PROGRESS = "ACCOUNT_DELETION_IN_PROGRESS"

UPDATABLE_FIELDS = frozenset(
    {
        "display_name",
        "timezone",
        "safety_buffer_inr",
        "default_horizon_days",
        "default_income_certainty",
    }
)


def account_deletion_in_progress() -> AppError:
    return AppError(
        status_code=403,
        code=ACCOUNT_DELETION_IN_PROGRESS,
        message="Account deletion is in progress; this account can no longer be used.",
    )


class ProfileService:
    def __init__(self, session: Session) -> None:
        self._profiles = UserProfileRepository(session)
        self._deletions = AccountDeletionRequestRepository(session)

    def get_or_provision(self, user_id: UUID) -> UserProfile:
        self._profiles.insert_if_absent(user_id)
        profile = self._profiles.get(user_id)
        if profile is None:  # only possible if RLS binding is broken: fail closed
            raise RuntimeError("profile not visible after provisioning")
        return profile

    def get_active_profile(self, user_id: UUID) -> UserProfile:
        """Enforce the account-deletion lockout, then provision if needed.

        Any ``app.account_deletion_requests`` row (active or ``COMPLETED``)
        locks the account. It is checked *before* provisioning, so a still-valid
        token of a purged user can never re-create an empty profile.
        """
        if self._deletions.exists_for_user(user_id):
            raise account_deletion_in_progress()
        profile = self.get_or_provision(user_id)
        if profile.deletion_requested_at is not None:
            raise account_deletion_in_progress()
        return profile

    def update_profile(self, user_id: UUID, changes: dict[str, Any]) -> UserProfile:
        unexpected = set(changes) - UPDATABLE_FIELDS
        if unexpected:
            raise ValueError(f"not updatable: {sorted(unexpected)}")
        # The row is locked against concurrent deletion requests by the UPDATE
        # itself; re-check the lockout on the returned row.
        updated = self._profiles.update(user_id, changes)
        if updated is None:
            raise RuntimeError("profile not visible for update")
        if updated.deletion_requested_at is not None:
            raise account_deletion_in_progress()
        return updated
