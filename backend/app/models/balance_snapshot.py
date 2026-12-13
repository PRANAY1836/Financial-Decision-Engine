"""ORM mapping for ``app.balance_snapshots`` (DDL lives in Alembic revision 0003).

Snapshots are immutable: the runtime role has SELECT and INSERT only.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Date, DateTime, Numeric, SmallInteger, String, Uuid, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class BalanceSnapshot(Base):
    __tablename__ = "balance_snapshots"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True))
    account_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True))
    balance_inr: Mapped[Decimal] = mapped_column(Numeric(14, 2, asdecimal=True))
    balance_basis: Mapped[str] = mapped_column(String(20), server_default="AVAILABLE")
    boundary_mode: Mapped[str] = mapped_column(String(20))
    cutoff_rank: Mapped[int] = mapped_column(SmallInteger)
    snapshot_date: Mapped[date] = mapped_column(Date)
    snapshot_time_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    snapshot_timezone: Mapped[str] = mapped_column(String(64))
    normalized_effective_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    note: Mapped[str | None] = mapped_column(String(280))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
