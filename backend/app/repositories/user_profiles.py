"""Data access for ``app.user_profiles``.

Every query runs inside an RLS-bound transaction (see ``app.db.rls``); the
explicit ``user_id`` predicates are defence in depth on top of the policy.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.user_profile import UserProfile


class UserProfileRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def insert_if_absent(self, user_id: UUID) -> None:
        """Idempotent provisioning: INSERT ... ON CONFLICT (user_id) DO NOTHING."""
        statement = (
            insert(UserProfile)
            .values(user_id=user_id)
            .on_conflict_do_nothing(index_elements=[UserProfile.user_id])
        )
        self._session.execute(statement)

    def get(self, user_id: UUID) -> UserProfile | None:
        return self._session.execute(
            select(UserProfile).where(UserProfile.user_id == user_id)
        ).scalar_one_or_none()

    def update(self, user_id: UUID, values: dict[str, Any]) -> UserProfile | None:
        statement = (
            update(UserProfile)
            .where(UserProfile.user_id == user_id)
            .values(**values, updated_at=func.now())
            .returning(UserProfile)
            # The row is usually already in the identity map (loaded by the
            # lockout check): overwrite it with the RETURNING values.
            .execution_options(synchronize_session=False, populate_existing=True)
        )
        return self._session.execute(statement).scalar_one_or_none()
