"""Data access for ``app.categories``."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import exists, func, insert, not_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models.category import Category


class CategoryRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def has_system_categories(self, user_id: UUID) -> bool:
        statement = select(
            exists().where(Category.user_id == user_id, Category.is_system.is_(True))
        )
        return bool(self._session.execute(statement).scalar_one())

    def insert_system_categories(self, user_id: UUID, starters: Sequence[tuple[str, str]]) -> None:
        """Idempotent seed: partial-index UPSERT (ADR-0005) that skips active duplicates.

        Concurrent first requests serialise on the unique index; the loser's
        rows become no-ops instead of errors.
        """
        statement = (
            pg_insert(Category)
            .values(
                [
                    {"user_id": user_id, "kind": kind, "name": name, "is_system": True}
                    for kind, name in starters
                ]
            )
            .on_conflict_do_nothing(
                index_elements=[Category.user_id, Category.kind, func.lower(Category.name)],
                index_where=not_(Category.is_archived),
            )
        )
        self._session.execute(statement)

    def create(self, user_id: UUID, *, name: str, kind: str) -> Category:
        statement = (
            insert(Category).values(user_id=user_id, name=name, kind=kind).returning(Category)
        )
        return self._session.execute(statement).scalar_one()

    def get(self, user_id: UUID, category_id: UUID, *, lock: bool = False) -> Category | None:
        statement = select(Category).where(Category.user_id == user_id, Category.id == category_id)
        if lock:
            # Blocks a concurrent archive until this transaction ends.
            statement = statement.with_for_update(read=True)
        return self._session.execute(
            statement.execution_options(populate_existing=True)
        ).scalar_one_or_none()

    def get_many(
        self, user_id: UUID, category_ids: Sequence[UUID], *, lock: bool = False
    ) -> list[Category]:
        if not category_ids:
            return []
        statement = select(Category).where(
            Category.user_id == user_id, Category.id.in_(list(category_ids))
        )
        if lock:
            statement = statement.with_for_update(read=True)
        return list(
            self._session.execute(statement.execution_options(populate_existing=True)).scalars()
        )

    def list_for_user(
        self, user_id: UUID, *, kind: str | None, include_archived: bool
    ) -> list[Category]:
        statement = select(Category).where(Category.user_id == user_id)
        if kind is not None:
            statement = statement.where(Category.kind == kind)
        if not include_archived:
            statement = statement.where(Category.is_archived.is_(False))
        statement = statement.order_by(
            Category.kind, Category.is_archived, func.lower(Category.name), Category.id
        )
        return list(self._session.execute(statement).scalars())

    def update(self, user_id: UUID, category_id: UUID, values: dict[str, Any]) -> Category | None:
        statement = (
            update(Category)
            .where(Category.user_id == user_id, Category.id == category_id)
            .values(**values, updated_at=func.now())
            .returning(Category)
            .execution_options(synchronize_session=False, populate_existing=True)
        )
        return self._session.execute(statement).scalar_one_or_none()
