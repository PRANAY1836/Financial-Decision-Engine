"""ORM mapping for ``app.snapshot_transaction_decisions`` (DDL in Alembic revision 0004).

Records, per balance snapshot, whether a transaction on the *same* account is
already reflected in that snapshot (ADR-0001). Account-aware composite FKs make
a decision that mixes accounts impossible.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, String, Uuid, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

DECISIONS = ("INCLUDED_IN_SNAPSHOT", "EXCLUDED_FROM_SNAPSHOT")


class SnapshotTransactionDecision(Base):
    __tablename__ = "snapshot_transaction_decisions"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True))
    account_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True))
    snapshot_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True))
    transaction_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True))
    decision: Mapped[str] = mapped_column(String(30))
    reason: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
