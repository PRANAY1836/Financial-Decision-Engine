"""Category use cases: idempotent starter seeding, custom categories, archive."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.db.errors import is_unique_violation
from app.models.category import Category
from app.repositories.categories import CategoryRepository
from app.services.errors import not_found

CATEGORY_NAME_INDEX = "ux_categories_user_id_kind_active_name"
UPDATABLE_FIELDS = frozenset({"name", "is_archived"})

# Practical India-relevant starter set (is_system = true).
STARTER_CATEGORIES: tuple[tuple[str, str], ...] = (
    ("EXPENSE", "Rent & Housing"),
    ("EXPENSE", "Groceries"),
    ("EXPENSE", "Dining & Food Delivery"),
    ("EXPENSE", "Transport & Fuel"),
    ("EXPENSE", "Utilities & Bills"),
    ("EXPENSE", "Subscriptions"),
    ("EXPENSE", "Healthcare"),
    ("EXPENSE", "Shopping"),
    ("EXPENSE", "Education"),
    ("EXPENSE", "Miscellaneous"),
    ("INCOME", "Salary"),
    ("INCOME", "Freelance / Side Income"),
    ("INCOME", "Interest & Refunds"),
    ("INCOME", "Other Income"),
)


def category_name_conflict() -> AppError:
    return AppError(
        status_code=409,
        code="CATEGORY_NAME_CONFLICT",
        message="An active category of this kind with this name already exists.",
    )


class CategoryService:
    def __init__(self, session: Session) -> None:
        self._categories = CategoryRepository(session)

    def ensure_starter_categories(self, user_id: UUID) -> None:
        """Seed the starter set once per user.

        Runs only while the user has no system categories at all (archived or
        renamed ones count), so archiving a starter never brings it back. An
        active custom category with the same kind and name is left alone.
        """
        if not self._categories.has_system_categories(user_id):
            self._categories.insert_system_categories(user_id, STARTER_CATEGORIES)

    def list_for_user(
        self, user_id: UUID, *, kind: str | None, include_archived: bool
    ) -> list[Category]:
        self.ensure_starter_categories(user_id)
        return self._categories.list_for_user(user_id, kind=kind, include_archived=include_archived)

    def create(self, user_id: UUID, *, name: str, kind: str) -> Category:
        try:
            return self._categories.create(user_id, name=name, kind=kind)
        except IntegrityError as exc:
            if is_unique_violation(exc, CATEGORY_NAME_INDEX):
                raise category_name_conflict() from None
            raise

    def update(self, user_id: UUID, category_id: UUID, changes: dict[str, Any]) -> Category:
        unexpected = set(changes) - UPDATABLE_FIELDS
        if unexpected:
            raise ValueError(f"not updatable: {sorted(unexpected)}")
        try:
            category = self._categories.update(user_id, category_id, changes)
        except IntegrityError as exc:
            if is_unique_violation(exc, CATEGORY_NAME_INDEX):
                raise category_name_conflict() from None
            raise
        if category is None:
            raise not_found("Category")
        return category
