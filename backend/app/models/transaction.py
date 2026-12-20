"""ORM mapping for ``app.transactions`` (DDL lives in Alembic revisions 0004 and 0006).

Transactions are voided (``status = 'VOIDED'``), never deleted: the runtime
role has SELECT, INSERT and UPDATE only. ``import_batch_id`` (revision 0006)
links a transaction created by a CSV import to its batch.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Date, DateTime, Numeric, String, Uuid, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

TXN_TYPES = ("EXPENSE", "INCOME", "REFUND", "TRANSFER_OUT", "TRANSFER_IN")
TRANSFER_TXN_TYPES = ("TRANSFER_OUT", "TRANSFER_IN")
# Direction is derived from the type, never chosen by the client.
DIRECTION_BY_TYPE = {
    "EXPENSE": "DEBIT",
    "TRANSFER_OUT": "DEBIT",
    "INCOME": "CREDIT",
    "REFUND": "CREDIT",
    "TRANSFER_IN": "CREDIT",
}


class Transaction(Base):
    __tablename__ = "transactions"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True))
    account_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True))
    category_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    transfer_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    txn_type: Mapped[str] = mapped_column(String(20))
    direction: Mapped[str] = mapped_column(String(10))
    amount_inr: Mapped[Decimal] = mapped_column(Numeric(14, 2, asdecimal=True))
    txn_date: Mapped[date] = mapped_column(Date)
    txn_time_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    merchant_or_title: Mapped[str] = mapped_column(String(160))
    note: Mapped[str | None] = mapped_column(String(280))
    status: Mapped[str] = mapped_column(String(20), server_default="POSTED")
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    void_reason: Mapped[str | None] = mapped_column(String(200))
    import_batch_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
