"""Data access for ``app.transfers`` (insert, read, update; never delete)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import func, insert, select, update
from sqlalchemy.orm import Session

from app.models.transfer import Transfer

LIST_ORDER = (Transfer.transfer_date.desc(), Transfer.created_at.desc(), Transfer.id.desc())


class TransferRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def create(self, user_id: UUID, values: dict[str, Any]) -> Transfer:
        statement = insert(Transfer).values(user_id=user_id, **values).returning(Transfer)
        return self._session.execute(statement).scalar_one()

    def exists(self, user_id: UUID, transfer_id: UUID) -> bool:
        found = self._session.execute(
            select(Transfer.id).where(Transfer.user_id == user_id, Transfer.id == transfer_id)
        ).scalar_one_or_none()
        return found is not None

    def list_for_user(
        self, user_id: UUID, *, include_voided: bool, limit: int, offset: int
    ) -> list[Transfer]:
        statement = select(Transfer).where(Transfer.user_id == user_id)
        if not include_voided:
            statement = statement.where(Transfer.status != "VOIDED")
        statement = statement.order_by(*LIST_ORDER).limit(limit).offset(offset)
        return list(self._session.execute(statement).scalars())

    def void(self, user_id: UUID, transfer_id: UUID) -> Transfer | None:
        """Atomically void a POSTED transfer header (None if missing or already voided)."""
        statement = (
            update(Transfer)
            .where(
                Transfer.user_id == user_id,
                Transfer.id == transfer_id,
                Transfer.status == "POSTED",
            )
            .values(status="VOIDED", voided_at=func.now(), updated_at=func.now())
            .returning(Transfer)
            .execution_options(synchronize_session=False, populate_existing=True)
        )
        return self._session.execute(statement).scalar_one_or_none()
