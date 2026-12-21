"""Data access for ``app.audit_events`` (Milestone 10).

Append-only: insert and read, never update or delete (the API role has
neither privilege). Lists follow ``ix_audit_events_user_id_created_at``:
``created_at DESC, id DESC``.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import func, insert, select
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from app.models.audit_event import AuditEvent


class AuditEventRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def insert(self, user_id: UUID, values: dict[str, Any]) -> UUID:
        statement = insert(AuditEvent).values(user_id=user_id, **values).returning(AuditEvent.id)
        return self._session.execute(statement).scalar_one()

    def list_for_user(
        self,
        user_id: UUID,
        *,
        event_type: str | None,
        entity_type: str | None,
        limit: int,
        offset: int,
    ) -> tuple[list[AuditEvent], int]:
        conditions: list[ColumnElement[bool]] = [AuditEvent.user_id == user_id]
        if event_type is not None:
            conditions.append(AuditEvent.event_type == event_type)
        if entity_type is not None:
            conditions.append(AuditEvent.entity_type == entity_type)
        total = self._session.execute(
            select(func.count()).select_from(AuditEvent).where(*conditions)
        ).scalar_one()
        rows = self._session.execute(
            select(AuditEvent)
            .where(*conditions)
            .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
            .limit(limit)
            .offset(offset)
        ).scalars()
        return list(rows), int(total)
