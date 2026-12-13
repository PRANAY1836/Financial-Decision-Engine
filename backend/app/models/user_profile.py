"""ORM mapping for ``app.user_profiles`` (DDL lives in Alembic revision 0002)."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import CHAR, DateTime, Integer, Numeric, String, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class UserProfile(Base):
    __tablename__ = "user_profiles"

    # Supabase Auth subject. Intentionally no FK to auth.users (ADR-0007).
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    display_name: Mapped[str | None] = mapped_column(String(120))
    timezone: Mapped[str] = mapped_column(String(64), server_default="Asia/Kolkata")
    currency_code: Mapped[str] = mapped_column(CHAR(3), server_default="INR")
    safety_buffer_inr: Mapped[Decimal] = mapped_column(
        Numeric(14, 2, asdecimal=True), server_default="0.00"
    )
    default_horizon_days: Mapped[int] = mapped_column(Integer, server_default="30")
    default_income_certainty: Mapped[str] = mapped_column(
        String(20), server_default="CONFIRMED_ONLY"
    )
    deletion_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
