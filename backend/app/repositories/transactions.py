"""Data access for ``app.transactions`` (insert, read, update; never delete).

Runs inside the request's RLS-bound transaction; the explicit ``user_id``
predicates are defence in depth on top of the row-level security policy.
List ordering matches ``ix_transactions_user_id_account_id_txn_date``:
``txn_date DESC, created_at DESC, id DESC``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any
from uuid import UUID

from sqlalchemy import func, insert, select, update
from sqlalchemy.orm import Session

from app.models.transaction import Transaction

LIST_ORDER = (
    Transaction.txn_date.desc(),
    Transaction.created_at.desc(),
    Transaction.id.desc(),
)


@dataclass(frozen=True, slots=True)
class TransactionFilters:
    account_id: UUID | None = None
    category_id: UUID | None = None
    txn_type: str | None = None
    status: str | None = None
    from_date: date | None = None
    to_date: date | None = None
    include_voided: bool = False


class TransactionRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def create(self, user_id: UUID, values: dict[str, Any]) -> Transaction:
        statement = insert(Transaction).values(user_id=user_id, **values).returning(Transaction)
        return self._session.execute(statement).scalar_one()

    def get(self, user_id: UUID, transaction_id: UUID, *, lock: bool = False) -> Transaction | None:
        statement = select(Transaction).where(
            Transaction.user_id == user_id, Transaction.id == transaction_id
        )
        if lock:
            statement = statement.with_for_update()
        return self._session.execute(
            statement.execution_options(populate_existing=True)
        ).scalar_one_or_none()

    def get_on_account(
        self, user_id: UUID, account_id: UUID, transaction_id: UUID
    ) -> Transaction | None:
        return self._session.execute(
            select(Transaction).where(
                Transaction.user_id == user_id,
                Transaction.account_id == account_id,
                Transaction.id == transaction_id,
            )
        ).scalar_one_or_none()

    def list_for_user(
        self, user_id: UUID, filters: TransactionFilters, *, limit: int, offset: int
    ) -> list[Transaction]:
        statement = select(Transaction).where(Transaction.user_id == user_id)
        if filters.account_id is not None:
            statement = statement.where(Transaction.account_id == filters.account_id)
        if filters.category_id is not None:
            statement = statement.where(Transaction.category_id == filters.category_id)
        if filters.txn_type is not None:
            statement = statement.where(Transaction.txn_type == filters.txn_type)
        if filters.status is not None:
            # An explicit status wins over include_voided.
            statement = statement.where(Transaction.status == filters.status)
        elif not filters.include_voided:
            statement = statement.where(Transaction.status != "VOIDED")
        if filters.from_date is not None:
            statement = statement.where(Transaction.txn_date >= filters.from_date)
        if filters.to_date is not None:
            statement = statement.where(Transaction.txn_date <= filters.to_date)
        statement = statement.order_by(*LIST_ORDER).limit(limit).offset(offset)
        return list(self._session.execute(statement).scalars())

    def create_many(self, user_id: UUID, rows: Sequence[dict[str, Any]]) -> list[UUID]:
        """Insert several transactions; ids come back in the order of ``rows``."""
        if not rows:
            return []
        statement = insert(Transaction).returning(Transaction.id, sort_by_parameter_order=True)
        result = self._session.execute(statement, [{"user_id": user_id, **row} for row in rows])
        return list(result.scalars())

    def non_voided_on_account(
        self, user_id: UUID, account_id: UUID, *, from_date: date, to_date: date
    ) -> list[Transaction]:
        """Every non-voided transaction on the account in the date range, oldest write first."""
        statement = (
            select(Transaction)
            .where(
                Transaction.user_id == user_id,
                Transaction.account_id == account_id,
                Transaction.status != "VOIDED",
                Transaction.txn_date >= from_date,
                Transaction.txn_date <= to_date,
            )
            .order_by(Transaction.created_at, Transaction.id)
        )
        return list(self._session.execute(statement).scalars())

    def legs_for_transfers(self, user_id: UUID, transfer_ids: Sequence[UUID]) -> list[Transaction]:
        if not transfer_ids:
            return []
        statement = select(Transaction).where(
            Transaction.user_id == user_id, Transaction.transfer_id.in_(list(transfer_ids))
        )
        return list(self._session.execute(statement).scalars())

    def update(
        self, user_id: UUID, transaction_id: UUID, values: dict[str, Any]
    ) -> Transaction | None:
        statement = (
            update(Transaction)
            .where(Transaction.user_id == user_id, Transaction.id == transaction_id)
            .values(**values, updated_at=func.now())
            .returning(Transaction)
            .execution_options(synchronize_session=False, populate_existing=True)
        )
        return self._session.execute(statement).scalar_one_or_none()

    def void_standalone(
        self, user_id: UUID, transaction_id: UUID, *, void_reason: str | None
    ) -> Transaction | None:
        """Atomically void a non-transfer, not-yet-voided transaction (None otherwise)."""
        statement = (
            update(Transaction)
            .where(
                Transaction.user_id == user_id,
                Transaction.id == transaction_id,
                Transaction.transfer_id.is_(None),
                Transaction.status != "VOIDED",
            )
            .values(
                status="VOIDED",
                voided_at=func.now(),
                void_reason=void_reason,
                updated_at=func.now(),
            )
            .returning(Transaction)
            .execution_options(synchronize_session=False, populate_existing=True)
        )
        return self._session.execute(statement).scalar_one_or_none()

    def void_transfer_legs(
        self, user_id: UUID, transfer_id: UUID, *, void_reason: str | None
    ) -> list[Transaction]:
        # now() is the transaction start time: the legs get the header's voided_at.
        statement = (
            update(Transaction)
            .where(Transaction.user_id == user_id, Transaction.transfer_id == transfer_id)
            .values(
                status="VOIDED",
                voided_at=func.now(),
                void_reason=void_reason,
                updated_at=func.now(),
            )
            .returning(Transaction)
            .execution_options(synchronize_session=False, populate_existing=True)
        )
        return list(self._session.execute(statement).scalars())
