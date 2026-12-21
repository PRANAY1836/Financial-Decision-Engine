"""Data access for ``app.account_deletion_requests`` (API side: read and insert only).

Runs inside the request's RLS-bound transaction; ``fde_rls_user`` has
``SELECT`` and ``INSERT`` on the table and nothing else.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import insert, select
from sqlalchemy.orm import Session

from app.models.account_deletion_request import AccountDeletionRequest


class AccountDeletionRequestRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def latest(self, user_id: UUID) -> AccountDeletionRequest | None:
        return self._session.execute(
            select(AccountDeletionRequest)
            .where(AccountDeletionRequest.user_id == user_id)
            .order_by(AccountDeletionRequest.requested_at.desc(), AccountDeletionRequest.id.desc())
            .limit(1)
        ).scalar_one_or_none()

    def exists_for_user(self, user_id: UUID) -> bool:
        """Any request at all (active or COMPLETED) locks the account."""
        found = self._session.execute(
            select(AccountDeletionRequest.id)
            .where(AccountDeletionRequest.user_id == user_id)
            .limit(1)
        ).scalar_one_or_none()
        return found is not None

    def create(self, user_id: UUID) -> AccountDeletionRequest:
        return self._session.execute(
            insert(AccountDeletionRequest).values(user_id=user_id).returning(AccountDeletionRequest)
        ).scalar_one()
