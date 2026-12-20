"""Data access for ``app.csv_import_batches`` and ``app.csv_import_rows`` (never delete).

Batches list newest first (``created_at DESC, id DESC``); rows list in file
order (``row_number``).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import Uuid, column, func, insert, select, update, values
from sqlalchemy.orm import Session

from app.models.csv_import import CsvImportBatch, CsvImportRow


class CsvImportRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    # --- batches -----------------------------------------------------------------------------

    def create_batch(self, user_id: UUID, values_: dict[str, Any]) -> CsvImportBatch:
        statement = (
            insert(CsvImportBatch).values(user_id=user_id, **values_).returning(CsvImportBatch)
        )
        return self._session.execute(statement).scalar_one()

    def get_batch(
        self, user_id: UUID, batch_id: UUID, *, lock: bool = False
    ) -> CsvImportBatch | None:
        statement = select(CsvImportBatch).where(
            CsvImportBatch.user_id == user_id, CsvImportBatch.id == batch_id
        )
        if lock:
            # FOR UPDATE: two commits of the same batch serialize; the second sees COMMITTED.
            statement = statement.with_for_update()
        return self._session.execute(
            statement.execution_options(populate_existing=True)
        ).scalar_one_or_none()

    def list_batches(self, user_id: UUID, *, limit: int, offset: int) -> list[CsvImportBatch]:
        statement = (
            select(CsvImportBatch)
            .where(CsvImportBatch.user_id == user_id)
            .order_by(CsvImportBatch.created_at.desc(), CsvImportBatch.id.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(self._session.execute(statement).scalars())

    def update_batch(
        self, user_id: UUID, batch_id: UUID, values_: dict[str, Any]
    ) -> CsvImportBatch | None:
        statement = (
            update(CsvImportBatch)
            .where(CsvImportBatch.user_id == user_id, CsvImportBatch.id == batch_id)
            .values(**values_, updated_at=func.now())
            .returning(CsvImportBatch)
            .execution_options(synchronize_session=False, populate_existing=True)
        )
        return self._session.execute(statement).scalar_one_or_none()

    # --- rows --------------------------------------------------------------------------------

    def insert_rows(
        self, user_id: UUID, batch_id: UUID, rows: Sequence[dict[str, Any]]
    ) -> list[CsvImportRow]:
        statement = insert(CsvImportRow).returning(CsvImportRow, sort_by_parameter_order=True)
        result = self._session.execute(
            statement, [{"user_id": user_id, "batch_id": batch_id, **row} for row in rows]
        )
        return list(result.scalars())

    def rows_for_batch(self, user_id: UUID, batch_id: UUID) -> list[CsvImportRow]:
        statement = (
            select(CsvImportRow)
            .where(CsvImportRow.user_id == user_id, CsvImportRow.batch_id == batch_id)
            .order_by(CsvImportRow.row_number)
        )
        return list(
            self._session.execute(statement.execution_options(populate_existing=True)).scalars()
        )

    def set_status(
        self,
        user_id: UUID,
        row_ids: Sequence[UUID],
        status: str,
        *,
        error_message: str | None = None,
    ) -> None:
        if not row_ids:
            return
        self._session.execute(
            update(CsvImportRow)
            .where(CsvImportRow.user_id == user_id, CsvImportRow.id.in_(list(row_ids)))
            .values(status=status, error_message=error_message)
            .execution_options(synchronize_session=False)
        )

    def mark_imported(self, user_id: UUID, created: Sequence[tuple[UUID, UUID]]) -> None:
        """Rows -> IMPORTED with their new transaction, in one UPDATE ... FROM (VALUES ...)."""
        if not created:
            return
        mapping = (
            values(column("row_id", Uuid), column("transaction_id", Uuid), name="created")
            .data(list(created))
            .alias("created")
        )
        self._session.execute(
            update(CsvImportRow)
            .where(CsvImportRow.user_id == user_id, CsvImportRow.id == mapping.c.row_id)
            .values(status="IMPORTED", created_transaction_id=mapping.c.transaction_id)
            .execution_options(synchronize_session=False)
        )
