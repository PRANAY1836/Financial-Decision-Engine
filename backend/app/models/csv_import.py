"""ORM mappings for ``app.csv_import_batches`` and ``app.csv_import_rows`` (revision 0006).

A batch is one uploaded file for one account: ``PREVIEWED`` after parsing,
``COMMITTED`` once its rows became transactions (``FAILED`` is allowed by the
schema but not produced by the Milestone 6 API). Each data row is stored with
its parse result (``VALID``/``DUPLICATE``/``ERROR``); a commit turns ``VALID``
rows into ``IMPORTED`` (linked to the new transaction) or ``SKIPPED``.
Batches and rows are kept as the import audit trail, never deleted.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import CHAR, Date, DateTime, Integer, Numeric, String, Uuid, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

BATCH_STATUSES = ("PREVIEWED", "COMMITTED", "FAILED")
ROW_STATUSES = ("VALID", "DUPLICATE", "ERROR", "IMPORTED", "SKIPPED")


class CsvImportBatch(Base):
    __tablename__ = "csv_import_batches"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True))
    account_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True))
    filename: Mapped[str] = mapped_column(String(255))
    file_sha256: Mapped[str] = mapped_column(CHAR(64))
    status: Mapped[str] = mapped_column(String(20), server_default="PREVIEWED")
    total_rows: Mapped[int] = mapped_column(Integer, server_default="0")
    valid_rows: Mapped[int] = mapped_column(Integer, server_default="0")
    duplicate_rows: Mapped[int] = mapped_column(Integer, server_default="0")
    error_rows: Mapped[int] = mapped_column(Integer, server_default="0")
    imported_rows: Mapped[int] = mapped_column(Integer, server_default="0")
    committed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CsvImportRow(Base):
    __tablename__ = "csv_import_rows"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True))
    batch_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True))
    row_number: Mapped[int] = mapped_column(Integer)
    row_fingerprint: Mapped[str] = mapped_column(CHAR(64))
    status: Mapped[str] = mapped_column(String(20))
    parsed_txn_date: Mapped[date | None] = mapped_column(Date)
    parsed_txn_type: Mapped[str | None] = mapped_column(String(20))
    parsed_amount_inr: Mapped[Decimal | None] = mapped_column(Numeric(14, 2, asdecimal=True))
    parsed_merchant_or_title: Mapped[str | None] = mapped_column(String(160))
    parsed_category_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    error_message: Mapped[str | None] = mapped_column(String(280))
    created_transaction_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
