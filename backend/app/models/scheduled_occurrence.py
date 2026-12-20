"""ORM mapping for ``app.scheduled_occurrences`` (DDL lives in Alembic revision 0005).

An expected expense or income on a date: materialized from a recurring rule
(``rule_id``) or created once (``rule_id IS NULL``). It starts ``PENDING`` and
ends ``SKIPPED``, ``SETTLED_WITH_TXN`` (linked to a transaction) or
``SETTLED_MANUAL_NO_TXN``; ``ck_scheduled_occurrences_status_fields`` couples
the settlement columns to the status (ADR-0009). Never deleted.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Date, DateTime, Numeric, String, Uuid, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

OCCURRENCE_TYPES = ("EXPENSE", "INCOME")
OCCURRENCE_STATUSES = ("PENDING", "SKIPPED", "SETTLED_WITH_TXN", "SETTLED_MANUAL_NO_TXN")


class ScheduledOccurrence(Base):
    __tablename__ = "scheduled_occurrences"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True))
    rule_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    account_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True))
    category_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    title: Mapped[str] = mapped_column(String(160))
    occurrence_type: Mapped[str] = mapped_column(String(20))
    expected_date: Mapped[date] = mapped_column(Date)
    expected_amount_inr: Mapped[Decimal] = mapped_column(Numeric(14, 2, asdecimal=True))
    certainty: Mapped[str | None] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(30), server_default="PENDING")
    matched_transaction_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    settled_date: Mapped[date | None] = mapped_column(Date)
    settled_amount_inr: Mapped[Decimal | None] = mapped_column(Numeric(14, 2, asdecimal=True))
    settlement_timezone: Mapped[str | None] = mapped_column(String(64))
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    settlement_note: Mapped[str | None] = mapped_column(String(280))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
