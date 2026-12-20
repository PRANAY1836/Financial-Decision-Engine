"""ORM mapping for ``app.planned_savings_allocations`` (DDL lives in Alembic revision 0006).

An amount earmarked for a savings goal on a date (ADR-0006: ``EARMARK`` is the
only mode). It is ``PLANNED``, then ``COMPLETED`` or ``SKIPPED``; never deleted.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Date, DateTime, Numeric, String, Uuid, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

ALLOCATION_MODES = ("EARMARK",)
ALLOCATION_STATUSES = ("PLANNED", "COMPLETED", "SKIPPED")


class PlannedSavingsAllocation(Base):
    __tablename__ = "planned_savings_allocations"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True))
    goal_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True))
    source_account_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    allocation_mode: Mapped[str] = mapped_column(String(20), server_default="EARMARK")
    allocation_date: Mapped[date] = mapped_column(Date)
    amount_inr: Mapped[Decimal] = mapped_column(Numeric(14, 2, asdecimal=True))
    status: Mapped[str] = mapped_column(String(20), server_default="PLANNED")
    note: Mapped[str | None] = mapped_column(String(280))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
