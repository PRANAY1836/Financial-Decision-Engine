"""Data access for ``app.recurring_rules`` (insert, read, update; never delete)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import func, insert, select, update
from sqlalchemy.orm import Session

from app.models.recurring_rule import RecurringRule


class RecurringRuleRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def create(self, user_id: UUID, values: dict[str, Any]) -> RecurringRule:
        statement = insert(RecurringRule).values(user_id=user_id, **values).returning(RecurringRule)
        return self._session.execute(statement).scalar_one()

    def get(self, user_id: UUID, rule_id: UUID, *, lock: bool = False) -> RecurringRule | None:
        statement = select(RecurringRule).where(
            RecurringRule.user_id == user_id, RecurringRule.id == rule_id
        )
        if lock:
            statement = statement.with_for_update()
        return self._session.execute(
            statement.execution_options(populate_existing=True)
        ).scalar_one_or_none()

    def list_for_user(self, user_id: UUID, *, include_inactive: bool) -> list[RecurringRule]:
        statement = select(RecurringRule).where(RecurringRule.user_id == user_id)
        if not include_inactive:
            statement = statement.where(RecurringRule.is_active.is_(True))
        statement = statement.order_by(
            RecurringRule.is_active.desc(), RecurringRule.title, RecurringRule.id
        )
        return list(self._session.execute(statement).scalars())

    def update(self, user_id: UUID, rule_id: UUID, values: dict[str, Any]) -> RecurringRule | None:
        statement = (
            update(RecurringRule)
            .where(RecurringRule.user_id == user_id, RecurringRule.id == rule_id)
            .values(**values, updated_at=func.now())
            .returning(RecurringRule)
        )
        return self._session.execute(
            statement.execution_options(populate_existing=True)
        ).scalar_one_or_none()
