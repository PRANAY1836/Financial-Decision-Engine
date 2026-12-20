"""ORM mapping for ``app.purchase_scenarios`` (DDL lives in Alembic revision 0007).

The saved inputs of a Purchase Impact Simulator scenario: what to buy, when,
over which planning horizon, and optionally the hypothetical EMI terms. The
evaluation itself is always recomputed against the live baseline and never
stored. Scenarios are archived (``is_archived = true``), never deleted.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, Integer, Numeric, String, Text, Uuid, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class PurchaseScenario(Base):
    __tablename__ = "purchase_scenarios"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True))
    title: Mapped[str] = mapped_column(String(160))
    purchase_amount_inr: Mapped[Decimal] = mapped_column(Numeric(14, 2, asdecimal=True))
    target_date: Mapped[date] = mapped_column(Date)
    horizon_days: Mapped[int] = mapped_column(Integer, server_default=text("30"))
    income_certainty: Mapped[str] = mapped_column(
        String(24), server_default=text("'CONFIRMED_ONLY'")
    )
    emi_mode: Mapped[str | None] = mapped_column(String(24))
    down_payment_inr: Mapped[Decimal] = mapped_column(
        Numeric(14, 2, asdecimal=True), server_default=text("0.00")
    )
    tenure_months: Mapped[int | None] = mapped_column(Integer)
    annual_interest_rate_pct: Mapped[Decimal | None] = mapped_column(Numeric(6, 3, asdecimal=True))
    processing_fee_inr: Mapped[Decimal] = mapped_column(
        Numeric(14, 2, asdecimal=True), server_default=text("0.00")
    )
    apply_gst_on_interest: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    notes: Mapped[str | None] = mapped_column(Text)
    is_archived: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
