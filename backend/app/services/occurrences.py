"""Scheduled occurrences: one-off creation, listing, matching and settlement (Milestone 5).

ADR-0004 (occurrences), ADR-0009 (status-coupled settlement, never deleted).

* Only a PENDING occurrence can be settled or skipped (409 OCCURRENCE_NOT_PENDING).
  The occurrence row is locked FOR UPDATE first, so two settlements of the same
  occurrence serialize and the second one gets 409.
* ``settle-with-transaction`` links a non-voided (409 TRANSACTION_VOIDED),
  non-transfer transaction of the same type (422 TRANSACTION_TYPE_MISMATCH)
  that no other occurrence links to (409 TRANSACTION_ALREADY_MATCHED). The
  transaction row is locked FOR UPDATE, which also serializes two occurrences
  racing for the same transaction; the partial unique index
  ``ux_scheduled_occurrences_user_id_matched_transaction_id`` is the backstop.
* ``settle-manual`` needs ``settled_date <= d0``, the caller's local date in the
  profile timezone (422 SETTLEMENT_DATE_IN_FUTURE); ``settlement_timezone`` is
  the profile timezone captured by the server, never sent by the client.
* Match candidates are scored by ``app.domain.reconciliation`` among the
  unmatched, eligible transactions dated within +-31 days of the expected date;
  at most 25 are returned.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Final
from uuid import UUID

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.db.errors import is_unique_violation
from app.domain.reconciliation import (
    MatchScore,
    OccurrenceFacts,
    TransactionFacts,
    rank_candidates,
)
from app.models.scheduled_occurrence import ScheduledOccurrence
from app.models.transaction import Transaction
from app.repositories.scheduled_occurrences import (
    OccurrenceFilters,
    ScheduledOccurrenceRepository,
)
from app.repositories.transactions import TransactionRepository
from app.services.errors import not_found
from app.services.references import ReferenceChecks
from app.services.transactions import TRANSACTION_VOIDED

OCCURRENCE_NOT_PENDING: Final = "OCCURRENCE_NOT_PENDING"
TRANSACTION_ALREADY_MATCHED: Final = "TRANSACTION_ALREADY_MATCHED"
TRANSACTION_TYPE_MISMATCH: Final = "TRANSACTION_TYPE_MISMATCH"
SETTLEMENT_DATE_IN_FUTURE: Final = "SETTLEMENT_DATE_IN_FUTURE"
MATCHED_TRANSACTION_INDEX: Final = "ux_scheduled_occurrences_user_id_matched_transaction_id"

CANDIDATE_WINDOW_DAYS: Final = 31
MAX_CANDIDATES: Final = 25


def occurrence_not_pending(current: str) -> AppError:
    return AppError(
        status_code=409,
        code=OCCURRENCE_NOT_PENDING,
        message=f"Only a PENDING occurrence can be changed (this one is {current}).",
    )


def transaction_already_matched() -> AppError:
    return AppError(
        status_code=409,
        code=TRANSACTION_ALREADY_MATCHED,
        message="The transaction already settles another occurrence.",
    )


def transaction_type_mismatch(occurrence_type: str) -> AppError:
    return AppError(
        status_code=422,
        code=TRANSACTION_TYPE_MISMATCH,
        message=f"An {occurrence_type} occurrence can only be settled by an "
        f"{occurrence_type} transaction (never a transfer leg).",
    )


def transaction_voided_for_settlement() -> AppError:
    return AppError(
        status_code=409,
        code=TRANSACTION_VOIDED,
        message="A voided transaction cannot settle an occurrence.",
    )


def settlement_date_in_future() -> AppError:
    return AppError(
        status_code=422,
        code=SETTLEMENT_DATE_IN_FUTURE,
        message="The settlement date cannot be after today in your timezone.",
    )


@dataclass(frozen=True, slots=True)
class NewOccurrence:
    account_id: UUID
    title: str
    occurrence_type: str
    expected_date: date
    expected_amount_inr: Decimal
    category_id: UUID | None = None
    certainty: str | None = None


@dataclass(frozen=True, slots=True)
class ManualSettlement:
    settled_date: date
    settled_amount_inr: Decimal
    settlement_note: str | None = None


@dataclass(frozen=True, slots=True)
class Candidate:
    transaction: Transaction
    match: MatchScore


def occurrence_facts(occurrence: ScheduledOccurrence) -> OccurrenceFacts:
    return OccurrenceFacts(
        occurrence_type=occurrence.occurrence_type,
        expected_date=occurrence.expected_date,
        expected_amount_inr=occurrence.expected_amount_inr,
        account_id=occurrence.account_id,
        category_id=occurrence.category_id,
        title=occurrence.title,
    )


def transaction_facts(txn: Transaction) -> TransactionFacts:
    return TransactionFacts(
        transaction_id=txn.id,
        txn_type=txn.txn_type,
        status=txn.status,
        transfer_id=txn.transfer_id,
        txn_date=txn.txn_date,
        amount_inr=txn.amount_inr,
        account_id=txn.account_id,
        category_id=txn.category_id,
        merchant_or_title=txn.merchant_or_title,
    )


class OccurrenceService:
    def __init__(self, session: Session) -> None:
        self._occurrences = ScheduledOccurrenceRepository(session)
        self._transactions = TransactionRepository(session)
        self._refs = ReferenceChecks(session)

    def create(self, user_id: UUID, data: NewOccurrence) -> ScheduledOccurrence:
        if (data.occurrence_type == "INCOME") != (data.certainty is not None):
            raise AppError(
                status_code=422,
                code="VALIDATION_ERROR",
                message="INCOME occurrences need a certainty; EXPENSE occurrences cannot have one.",
            )
        self._refs.active_account(user_id, data.account_id)
        if data.category_id is not None:
            self._refs.category_of_kind(
                user_id, data.category_id, data.occurrence_type, "occurrence"
            )
        return self._occurrences.create(
            user_id,
            {
                "rule_id": None,
                "account_id": data.account_id,
                "category_id": data.category_id,
                "title": data.title,
                "occurrence_type": data.occurrence_type,
                "expected_date": data.expected_date,
                "expected_amount_inr": data.expected_amount_inr,
                "certainty": data.certainty,
            },
        )

    def list_for_user(
        self, user_id: UUID, filters: OccurrenceFilters, *, limit: int, offset: int
    ) -> list[ScheduledOccurrence]:
        return self._occurrences.list_for_user(user_id, filters, limit=limit, offset=offset)

    def get(self, user_id: UUID, occurrence_id: UUID) -> ScheduledOccurrence:
        occurrence = self._occurrences.get(user_id, occurrence_id)
        if occurrence is None:
            raise not_found("Occurrence")
        return occurrence

    def match_candidates(self, user_id: UUID, occurrence_id: UUID) -> list[Candidate]:
        occurrence = self._pending(user_id, occurrence_id, lock=False)
        window = timedelta(days=CANDIDATE_WINDOW_DAYS)
        transactions = self._occurrences.unmatched_transactions(
            user_id,
            txn_type=occurrence.occurrence_type,
            from_date=occurrence.expected_date - window,
            to_date=occurrence.expected_date + window,
        )
        by_id = {t.id: t for t in transactions}
        ranked = rank_candidates(
            occurrence_facts(occurrence), (transaction_facts(t) for t in transactions)
        )
        return [Candidate(by_id[m.transaction_id], m) for m in ranked[:MAX_CANDIDATES]]

    def settle_with_transaction(
        self, user_id: UUID, occurrence_id: UUID, transaction_id: UUID
    ) -> ScheduledOccurrence:
        occurrence = self._pending(user_id, occurrence_id, lock=True)
        txn = self._transactions.get(user_id, transaction_id, lock=True)
        if txn is None:
            raise not_found("Transaction")
        if txn.status == "VOIDED":
            raise transaction_voided_for_settlement()
        if txn.transfer_id is not None or txn.txn_type != occurrence.occurrence_type:
            raise transaction_type_mismatch(occurrence.occurrence_type)
        if self._occurrences.is_transaction_matched(user_id, txn.id):
            raise transaction_already_matched()
        try:
            return self._settle(
                user_id,
                occurrence,
                {
                    "status": "SETTLED_WITH_TXN",
                    "matched_transaction_id": txn.id,
                    "settled_date": txn.txn_date,
                    "settled_amount_inr": txn.amount_inr,
                    "settled_at": func.now(),
                },
            )
        except IntegrityError as exc:  # pragma: no cover - serialized by the row lock
            if is_unique_violation(exc, MATCHED_TRANSACTION_INDEX):
                raise transaction_already_matched() from None
            raise

    def settle_manual(
        self,
        user_id: UUID,
        occurrence_id: UUID,
        data: ManualSettlement,
        *,
        timezone: str,
        today: date,
    ) -> ScheduledOccurrence:
        occurrence = self._pending(user_id, occurrence_id, lock=True)
        if data.settled_date > today:
            raise settlement_date_in_future()
        return self._settle(
            user_id,
            occurrence,
            {
                "status": "SETTLED_MANUAL_NO_TXN",
                "settled_date": data.settled_date,
                "settled_amount_inr": data.settled_amount_inr,
                "settlement_timezone": timezone,
                "settled_at": func.now(),
                "settlement_note": data.settlement_note,
            },
        )

    def skip(self, user_id: UUID, occurrence_id: UUID, *, note: str | None) -> ScheduledOccurrence:
        occurrence = self._pending(user_id, occurrence_id, lock=True)
        return self._settle(user_id, occurrence, {"status": "SKIPPED", "settlement_note": note})

    def _pending(self, user_id: UUID, occurrence_id: UUID, *, lock: bool) -> ScheduledOccurrence:
        occurrence = self._occurrences.get(user_id, occurrence_id, lock=lock)
        if occurrence is None:
            raise not_found("Occurrence")
        if occurrence.status != "PENDING":
            raise occurrence_not_pending(occurrence.status)
        return occurrence

    def _settle(
        self, user_id: UUID, occurrence: ScheduledOccurrence, values: dict[str, object]
    ) -> ScheduledOccurrence:
        rows = self._occurrences.update(user_id, [occurrence.id], values)
        if not rows:  # pragma: no cover - the row is locked above
            raise not_found("Occurrence")
        return rows[0]
