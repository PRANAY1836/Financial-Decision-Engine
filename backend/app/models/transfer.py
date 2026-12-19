"""ORM mapping for ``app.transfers`` (DDL lives in Alembic revision 0004).

A transfer is a header row; its two legs are ``TRANSFER_OUT`` / ``TRANSFER_IN``
rows in ``app.transactions``. The deferred validator
``app.trg_verify_transfer_balance`` checks header and legs at COMMIT.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Date, DateTime, Numeric, String, Uuid, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class Transfer(Base):
    __tablename__ = "transfers"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True))
    from_account_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True))
    to_account_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True))
    amount_inr: Mapped[Decimal] = mapped_column(Numeric(14, 2, asdecimal=True))
    transfer_date: Mapped[date] = mapped_column(Date)
    transfer_time_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    note: Mapped[str | None] = mapped_column(String(280))
    status: Mapped[str] = mapped_column(String(20), server_default="POSTED")
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
