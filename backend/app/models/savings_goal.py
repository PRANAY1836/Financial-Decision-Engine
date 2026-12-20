"""ORM mapping for ``app.savings_goals`` (DDL lives in Alembic revision 0006).

A target amount the user is saving towards, optionally by a date and in a
dedicated account. Goals are archived (``is_archived = true``), never deleted.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, Numeric, String, Uuid, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class SavingsGoal(Base):
    __tablename__ = "savings_goals"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True))
    name: Mapped[str] = mapped_column(String(120))
    target_amount_inr: Mapped[Decimal] = mapped_column(Numeric(14, 2, asdecimal=True))
    target_date: Mapped[date | None] = mapped_column(Date)
    dedicated_account_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    is_archived: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    note: Mapped[str | None] = mapped_column(String(280))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
