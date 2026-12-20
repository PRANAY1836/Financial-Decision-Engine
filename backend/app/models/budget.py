"""ORM mapping for ``app.budgets`` (DDL lives in Alembic revision 0005).

One monthly spending limit per (user, EXPENSE category, month). ``month_start``
is always the first day of the month (CHECK). Budgets are settings, so the
runtime role may delete them.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Date, DateTime, Numeric, Uuid, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class Budget(Base):
    __tablename__ = "budgets"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True))
    category_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True))
    month_start: Mapped[date] = mapped_column(Date)
    limit_inr: Mapped[Decimal] = mapped_column(Numeric(14, 2, asdecimal=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
