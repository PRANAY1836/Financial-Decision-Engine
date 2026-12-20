"""Ownership and state checks for the accounts/categories a Milestone 5 row points at.

* An account must belong to the caller (404 NOT_FOUND) and be active
  (409 ACCOUNT_ARCHIVED).
* A category must belong to the caller (404 NOT_FOUND), be active
  (409 CATEGORY_ARCHIVED) and have the expected kind (422, code chosen by
  the caller).

Rows are locked FOR SHARE, so a concurrent archive cannot interleave with the
check (same rule as Milestone 4).
"""

from __future__ import annotations

from typing import Final
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models.account import Account
from app.models.category import Category
from app.repositories.accounts import AccountRepository
from app.repositories.categories import CategoryRepository
from app.services.errors import not_found
from app.services.transactions import ACCOUNT_ARCHIVED, CATEGORY_KIND_MISMATCH, category_archived

BUDGET_CATEGORY_MUST_BE_EXPENSE: Final = "BUDGET_CATEGORY_MUST_BE_EXPENSE"


def account_archived() -> AppError:
    return AppError(status_code=409, code=ACCOUNT_ARCHIVED, message="The account is archived.")


def category_kind_mismatch(item: str, kind: str) -> AppError:
    return AppError(
        status_code=422,
        code=CATEGORY_KIND_MISMATCH,
        message=f"An {kind} {item} needs an {kind} category.",
    )


def budget_category_must_be_expense() -> AppError:
    return AppError(
        status_code=422,
        code=BUDGET_CATEGORY_MUST_BE_EXPENSE,
        message="Budgets can only be set for EXPENSE categories.",
    )


class ReferenceChecks:
    def __init__(self, session: Session) -> None:
        self._accounts = AccountRepository(session)
        self._categories = CategoryRepository(session)

    def active_account(self, user_id: UUID, account_id: UUID) -> Account:
        account = self._accounts.get(user_id, account_id, lock=True)
        if account is None:
            raise not_found("Account")
        if account.is_archived:
            raise account_archived()
        return account

    def active_category(self, user_id: UUID, category_id: UUID) -> Category:
        category = self._categories.get(user_id, category_id, lock=True)
        if category is None:
            raise not_found("Category")
        if category.is_archived:
            raise category_archived()
        return category

    def category_of_kind(self, user_id: UUID, category_id: UUID, kind: str, item: str) -> Category:
        category = self.active_category(user_id, category_id)
        if category.kind != kind:
            raise category_kind_mismatch(item, kind)
        return category
