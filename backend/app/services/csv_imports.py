"""Two-step CSV import: preview (parse, classify, store) then commit (Milestone 6).

* **Preview** needs the caller's active account (404 / 409 ACCOUNT_ARCHIVED).
  ``app.domain.csv_import`` parses the file (file-level problems are refused
  with 413 CSV_FILE_TOO_LARGE or a 422 ``CSV_*`` code and nothing is stored);
  each row is VALID or ERROR, and VALID rows whose fingerprint matches a
  non-voided transaction already on the account become DUPLICATE. The batch
  (``PREVIEWED``) and every row are stored.
* **Commit** locks the batch FOR UPDATE (a second commit gets
  409 IMPORT_BATCH_ALREADY_COMMITTED) and the account FOR NO KEY UPDATE (two
  commits on one account run one after the other, so the duplicate re-check
  below sees the other's transactions). The account must still be active.
  ``skip_row_ids`` must all belong to the batch (422 IMPORT_ROW_NOT_IN_BATCH).
  VALID rows are re-checked against the account first (a row that became a
  duplicate since the preview is marked DUPLICATE); every remaining VALID row
  that is not skipped becomes a ``POSTED`` transaction with
  ``import_batch_id``, and its row ``IMPORTED``; skipped VALID rows become
  SKIPPED. With nothing to import: 422 NO_IMPORTABLE_ROWS and nothing changes.
  A row's category is kept only while it is still an active category of the
  kind the type needs; otherwise the transaction has no category.
* Everything happens in the request's single RLS transaction: a commit is all
  or nothing.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any, Final
from uuid import UUID

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.domain.csv_import import (
    CATEGORY_KIND_BY_TYPE,
    CSV_FILE_TOO_LARGE,
    DIRECTION_BY_TYPE,
    DUPLICATE,
    DUPLICATE_MESSAGE,
    VALID,
    CsvRejectedError,
    ExistingTransaction,
    ParsedRow,
    existing_fingerprints,
    mark_duplicates,
    normalize_category,
    parse_csv,
)
from app.models.csv_import import CsvImportBatch, CsvImportRow
from app.repositories.accounts import AccountRepository
from app.repositories.categories import CategoryRepository
from app.repositories.csv_imports import CsvImportRepository
from app.repositories.transactions import TransactionRepository
from app.services.errors import not_found
from app.services.references import ReferenceChecks, account_archived

IMPORT_BATCH_ALREADY_COMMITTED: Final = "IMPORT_BATCH_ALREADY_COMMITTED"
IMPORT_BATCH_NOT_PREVIEWED: Final = "IMPORT_BATCH_NOT_PREVIEWED"
IMPORT_ROW_NOT_IN_BATCH: Final = "IMPORT_ROW_NOT_IN_BATCH"
NO_IMPORTABLE_ROWS: Final = "NO_IMPORTABLE_ROWS"


def csv_rejected(exc: CsvRejectedError) -> AppError:
    status_code = 413 if exc.code == CSV_FILE_TOO_LARGE else 422
    return AppError(status_code=status_code, code=exc.code, message=exc.message)


def batch_already_committed() -> AppError:
    return AppError(
        status_code=409,
        code=IMPORT_BATCH_ALREADY_COMMITTED,
        message="This import has already been committed.",
    )


def batch_not_previewed(status: str) -> AppError:
    return AppError(
        status_code=409,
        code=IMPORT_BATCH_NOT_PREVIEWED,
        message=f"Only a PREVIEWED import can be committed (this one is {status}).",
    )


def row_not_in_batch(count: int) -> AppError:
    return AppError(
        status_code=422,
        code=IMPORT_ROW_NOT_IN_BATCH,
        message=f"{count} of the skip_row_ids do not belong to this import.",
    )


def no_importable_rows() -> AppError:
    return AppError(
        status_code=422,
        code=NO_IMPORTABLE_ROWS,
        message="No VALID row is left to import.",
    )


@dataclass(frozen=True, slots=True)
class BatchView:
    batch: CsvImportBatch
    rows: list[CsvImportRow]


def _row_values(row: ParsedRow) -> dict[str, Any]:
    return {
        "row_number": row.row_number,
        "row_fingerprint": row.row_fingerprint,
        "status": row.status,
        "parsed_txn_date": row.txn_date,
        "parsed_txn_type": row.txn_type,
        "parsed_amount_inr": row.amount_inr,
        "parsed_merchant_or_title": row.merchant_or_title,
        "parsed_category_id": row.category_id,
        "error_message": row.error_message,
    }


class CsvImportService:
    def __init__(self, session: Session) -> None:
        self._accounts = AccountRepository(session)
        self._categories = CategoryRepository(session)
        self._imports = CsvImportRepository(session)
        self._transactions = TransactionRepository(session)
        self._refs = ReferenceChecks(session)

    def preview(
        self, user_id: UUID, *, account_id: UUID, filename: str, payload: bytes
    ) -> BatchView:
        self._refs.active_account(user_id, account_id)
        try:
            parsed = parse_csv(
                payload, account_id=account_id, categories=self._category_lookup(user_id)
            )
        except CsvRejectedError as exc:
            raise csv_rejected(exc) from None
        existing = self._fingerprints_on_account(
            user_id, account_id, (row.txn_date for row in parsed.rows)
        )
        rows = mark_duplicates(parsed.rows, existing)
        counts = {status: sum(r.status == status for r in rows) for status in (VALID, DUPLICATE)}
        batch = self._imports.create_batch(
            user_id,
            {
                "account_id": account_id,
                "filename": filename,
                "file_sha256": parsed.file_sha256,
                "total_rows": len(rows),
                "valid_rows": counts[VALID],
                "duplicate_rows": counts[DUPLICATE],
                "error_rows": len(rows) - counts[VALID] - counts[DUPLICATE],
            },
        )
        stored = self._imports.insert_rows(user_id, batch.id, [_row_values(r) for r in rows])
        return BatchView(batch, stored)

    def list_batches(self, user_id: UUID, *, limit: int, offset: int) -> list[CsvImportBatch]:
        return self._imports.list_batches(user_id, limit=limit, offset=offset)

    def get(self, user_id: UUID, batch_id: UUID) -> BatchView:
        batch = self._imports.get_batch(user_id, batch_id)
        if batch is None:
            raise not_found("Import")
        return BatchView(batch, self._imports.rows_for_batch(user_id, batch_id))

    def commit(self, user_id: UUID, batch_id: UUID, *, skip_row_ids: Collection[UUID]) -> BatchView:
        batch = self._imports.get_batch(user_id, batch_id, lock=True)
        if batch is None:
            raise not_found("Import")
        if batch.status == "COMMITTED":
            raise batch_already_committed()
        if batch.status != "PREVIEWED":
            raise batch_not_previewed(batch.status)
        account = self._accounts.get_for_import(user_id, batch.account_id)
        if account is None:  # pragma: no cover - the composite FK keeps the account
            raise not_found("Account")
        if account.is_archived:
            raise account_archived()

        rows = self._imports.rows_for_batch(user_id, batch_id)
        skip = set(skip_row_ids)
        unknown = skip - {row.id for row in rows}
        if unknown:
            raise row_not_in_batch(len(unknown))
        valid = [row for row in rows if row.status == VALID]
        existing = self._fingerprints_on_account(
            user_id, batch.account_id, (row.parsed_txn_date for row in valid)
        )
        now_duplicate = [row for row in valid if row.row_fingerprint in existing]
        remaining = [row for row in valid if row.row_fingerprint not in existing]
        importable = [row for row in remaining if row.id not in skip]
        skipped = [row for row in remaining if row.id in skip]
        if not importable:
            raise no_importable_rows()

        kinds = self._active_category_kinds(
            user_id, {row.parsed_category_id for row in importable} - {None}
        )
        transaction_ids = self._transactions.create_many(
            user_id, [_transaction_values(batch, row, kinds) for row in importable]
        )
        self._imports.mark_imported(
            user_id, [(row.id, txn) for row, txn in zip(importable, transaction_ids, strict=True)]
        )
        self._imports.set_status(user_id, [row.id for row in skipped], "SKIPPED")
        self._imports.set_status(
            user_id,
            [row.id for row in now_duplicate],
            DUPLICATE,
            error_message=DUPLICATE_MESSAGE,
        )
        updated = self._imports.update_batch(
            user_id,
            batch_id,
            {
                "status": "COMMITTED",
                "committed_at": func.now(),
                "valid_rows": len(remaining),
                "duplicate_rows": batch.duplicate_rows + len(now_duplicate),
                "imported_rows": len(importable),
            },
        )
        if updated is None:  # pragma: no cover - the row is locked above
            raise not_found("Import")
        return BatchView(updated, self._imports.rows_for_batch(user_id, batch_id))

    # --- helpers -----------------------------------------------------------------------------

    def _category_lookup(self, user_id: UUID) -> dict[tuple[str, str], UUID]:
        lookup: dict[tuple[str, str], UUID] = {}
        for category in self._categories.list_for_user(user_id, kind=None, include_archived=False):
            lookup.setdefault((category.kind, normalize_category(category.name)), category.id)
        return lookup

    def _fingerprints_on_account(
        self, user_id: UUID, account_id: UUID, dates: Iterable[date | None]
    ) -> frozenset[str]:
        known = [d for d in dates if d is not None]
        if not known:
            return frozenset()
        transactions = self._transactions.non_voided_on_account(
            user_id, account_id, from_date=min(known), to_date=max(known)
        )
        return existing_fingerprints(
            account_id,
            (
                ExistingTransaction(t.txn_date, t.amount_inr, t.direction, t.merchant_or_title)
                for t in transactions
            ),
        )

    def _active_category_kinds(
        self, user_id: UUID, category_ids: set[UUID | None]
    ) -> dict[UUID, str]:
        """Kind of each still-active category, locked FOR SHARE (no concurrent archive)."""
        ids = [c for c in category_ids if c is not None]
        return {
            category.id: category.kind
            for category in self._categories.get_many(user_id, ids, lock=True)
            if not category.is_archived
        }


def _transaction_values(
    batch: CsvImportBatch, row: CsvImportRow, kinds: Mapping[UUID, str]
) -> dict[str, Any]:
    txn_type = row.parsed_txn_type
    if txn_type is None:  # pragma: no cover - ck_csv_import_rows_parsed_fields
        raise ValueError("a VALID row always has a type")
    category_id = row.parsed_category_id
    if category_id is not None and kinds.get(category_id) != CATEGORY_KIND_BY_TYPE[txn_type]:
        category_id = None  # archived (or gone) since the preview
    return {
        "account_id": batch.account_id,
        "category_id": category_id,
        "txn_type": txn_type,
        "direction": DIRECTION_BY_TYPE[txn_type],
        "amount_inr": row.parsed_amount_inr,
        "txn_date": row.parsed_txn_date,
        "merchant_or_title": row.parsed_merchant_or_title,
        "status": "POSTED",
        "import_batch_id": batch.id,
    }
