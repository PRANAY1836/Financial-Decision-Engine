"""Data access for ``app.accounts``.

Runs inside the request's RLS-bound transaction; the explicit ``user_id``
predicates are defence in depth on top of the row-level security policy.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import func, insert, select, update
from sqlalchemy.orm import Session

from app.models.account import Account


class AccountRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def create(self, user_id: UUID, *, name: str, account_type: str) -> Account:
        statement = (
            insert(Account)
            .values(user_id=user_id, name=name, account_type=account_type)
            .returning(Account)
        )
        return self._session.execute(statement).scalar_one()

    def get(self, user_id: UUID, account_id: UUID, *, lock: bool = False) -> Account | None:
        statement = select(Account).where(Account.user_id == user_id, Account.id == account_id)
        if lock:
            # Blocks a concurrent archive until this transaction ends.
            statement = statement.with_for_update(read=True)
        return self._session.execute(
            statement.execution_options(populate_existing=True)
        ).scalar_one_or_none()

    def get_for_import(self, user_id: UUID, account_id: UUID) -> Account | None:
        """FOR NO KEY UPDATE: two CSV commits on one account run one after the other."""
        statement = (
            select(Account)
            .where(Account.user_id == user_id, Account.id == account_id)
            .with_for_update(key_share=True)
        )
        return self._session.execute(
            statement.execution_options(populate_existing=True)
        ).scalar_one_or_none()

    def list_for_user(self, user_id: UUID, *, include_archived: bool) -> list[Account]:
        statement = select(Account).where(Account.user_id == user_id)
        if not include_archived:
            statement = statement.where(Account.is_archived.is_(False))
        statement = statement.order_by(Account.is_archived, func.lower(Account.name), Account.id)
        return list(self._session.execute(statement).scalars())

    def update(self, user_id: UUID, account_id: UUID, values: dict[str, Any]) -> Account | None:
        statement = (
            update(Account)
            .where(Account.user_id == user_id, Account.id == account_id)
            .values(**values, updated_at=func.now())
            .returning(Account)
            .execution_options(synchronize_session=False, populate_existing=True)
        )
        return self._session.execute(statement).scalar_one_or_none()
