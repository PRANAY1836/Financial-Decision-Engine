"""Expenses, income and refunds: create, list, edit and void (ADR-0009: never deleted).

* ``direction`` is derived from ``txn_type`` (EXPENSE -> DEBIT; INCOME and
  REFUND -> CREDIT); the client never chooses it.
* Transfer legs (``TRANSFER_OUT``/``TRANSFER_IN``) are created, edited and
  voided only through the transfer endpoints (409 TRANSFER_MANAGED_SEPARATELY).
* A category must belong to the caller (404), be active (409 CATEGORY_ARCHIVED)
  and match the type: EXPENSE and REFUND need an EXPENSE category, INCOME an
  INCOME category (422 CATEGORY_KIND_MISMATCH).
* New transactions need an active account (404 / 409 ACCOUNT_ARCHIVED). The
  account and category rows are locked FOR SHARE so a concurrent archive cannot
  interleave with the checks.
* Voiding a transaction that settled a scheduled occurrence reopens that
  occurrence (``PENDING``, settlement columns cleared) in the same RLS
  transaction, so a voided payment never counts as settled (Milestone 5 open
  item 10).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Final
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models.transaction import DIRECTION_BY_TYPE, Transaction
from app.repositories.accounts import AccountRepository
from app.repositories.categories import CategoryRepository
from app.repositories.scheduled_occurrences import ScheduledOccurrenceRepository
from app.repositories.transactions import TransactionFilters, TransactionRepository
from app.services.errors import not_found

ACCOUNT_ARCHIVED: Final = "ACCOUNT_ARCHIVED"
CATEGORY_ARCHIVED: Final = "CATEGORY_ARCHIVED"
CATEGORY_KIND_MISMATCH: Final = "CATEGORY_KIND_MISMATCH"
TRANSFER_MANAGED_SEPARATELY: Final = "TRANSFER_MANAGED_SEPARATELY"
TRANSACTION_VOIDED: Final = "TRANSACTION_VOIDED"
TRANSACTION_ALREADY_VOIDED: Final = "TRANSACTION_ALREADY_VOIDED"

# Which category kind each standalone transaction type may use.
CATEGORY_KIND_BY_TYPE: Final = {"EXPENSE": "EXPENSE", "REFUND": "EXPENSE", "INCOME": "INCOME"}
UPDATABLE_FIELDS: Final = frozenset(
    {"amount_inr", "category_id", "txn_date", "txn_time_at", "merchant_or_title", "note", "status"}
)


def account_archived() -> AppError:
    return AppError(
        status_code=409,
        code=ACCOUNT_ARCHIVED,
        message="Transactions cannot be added to an archived account.",
    )


def category_archived() -> AppError:
    return AppError(status_code=409, code=CATEGORY_ARCHIVED, message="The category is archived.")


def category_kind_mismatch(txn_type: str, expected_kind: str) -> AppError:
    return AppError(
        status_code=422,
        code=CATEGORY_KIND_MISMATCH,
        message=f"A {txn_type} transaction needs an {expected_kind} category.",
    )


def transfer_managed_separately() -> AppError:
    return AppError(
        status_code=409,
        code=TRANSFER_MANAGED_SEPARATELY,
        message="Transfer legs are changed only through their transfer.",
    )


def transaction_voided() -> AppError:
    return AppError(
        status_code=409, code=TRANSACTION_VOIDED, message="A voided transaction cannot be edited."
    )


def transaction_already_voided() -> AppError:
    return AppError(
        status_code=409,
        code=TRANSACTION_ALREADY_VOIDED,
        message="The transaction is already voided.",
    )


@dataclass(frozen=True, slots=True)
class NewTransaction:
    account_id: UUID
    txn_type: str
    amount_inr: Decimal
    txn_date: date
    merchant_or_title: str
    category_id: UUID | None = None
    txn_time_at: datetime | None = None
    note: str | None = None
    status: str = "POSTED"


class TransactionService:
    def __init__(self, session: Session) -> None:
        self._accounts = AccountRepository(session)
        self._categories = CategoryRepository(session)
        self._transactions = TransactionRepository(session)
        self._occurrences = ScheduledOccurrenceRepository(session)

    def create(self, user_id: UUID, data: NewTransaction) -> Transaction:
        if data.txn_type not in CATEGORY_KIND_BY_TYPE:
            raise ValueError(f"not a standalone transaction type: {data.txn_type}")
        account = self._accounts.get(user_id, data.account_id, lock=True)
        if account is None:
            raise not_found("Account")
        if account.is_archived:
            raise account_archived()
        if data.category_id is not None:
            self._check_category(user_id, data.category_id, data.txn_type)
        return self._transactions.create(
            user_id,
            {
                "account_id": data.account_id,
                "category_id": data.category_id,
                "txn_type": data.txn_type,
                "direction": DIRECTION_BY_TYPE[data.txn_type],
                "amount_inr": data.amount_inr,
                "txn_date": data.txn_date,
                "txn_time_at": data.txn_time_at,
                "merchant_or_title": data.merchant_or_title,
                "note": data.note,
                "status": data.status,
            },
        )

    def list_for_user(
        self, user_id: UUID, filters: TransactionFilters, *, limit: int, offset: int
    ) -> list[Transaction]:
        return self._transactions.list_for_user(user_id, filters, limit=limit, offset=offset)

    def get(self, user_id: UUID, transaction_id: UUID) -> Transaction:
        transaction = self._transactions.get(user_id, transaction_id)
        if transaction is None:
            raise not_found("Transaction")
        return transaction

    def update(self, user_id: UUID, transaction_id: UUID, changes: dict[str, Any]) -> Transaction:
        unexpected = set(changes) - UPDATABLE_FIELDS
        if unexpected:
            raise ValueError(f"not updatable: {sorted(unexpected)}")
        transaction = self._transactions.get(user_id, transaction_id, lock=True)
        if transaction is None:
            raise not_found("Transaction")
        if transaction.transfer_id is not None:
            raise transfer_managed_separately()
        if transaction.status == "VOIDED":
            raise transaction_voided()
        category_id = changes.get("category_id")
        if category_id is not None and category_id != transaction.category_id:
            self._check_category(user_id, category_id, transaction.txn_type)
        updated = self._transactions.update(user_id, transaction_id, changes)
        if updated is None:  # pragma: no cover - the row is locked above
            raise not_found("Transaction")
        return updated

    def void(self, user_id: UUID, transaction_id: UUID, *, void_reason: str | None) -> Transaction:
        voided = self._transactions.void_standalone(
            user_id, transaction_id, void_reason=void_reason
        )
        if voided is not None:
            # Same RLS transaction: the void and the reopen commit or roll back together.
            self._occurrences.reopen_matched_to(user_id, transaction_id)
            return voided
        existing = self._transactions.get(user_id, transaction_id)
        if existing is None:
            raise not_found("Transaction")
        if existing.transfer_id is not None:
            raise transfer_managed_separately()
        raise transaction_already_voided()

    def _check_category(self, user_id: UUID, category_id: UUID, txn_type: str) -> None:
        category = self._categories.get(user_id, category_id, lock=True)
        if category is None:
            raise not_found("Category")
        if category.is_archived:
            raise category_archived()
        expected_kind = CATEGORY_KIND_BY_TYPE[txn_type]
        if category.kind != expected_kind:
            raise category_kind_mismatch(txn_type, expected_kind)
