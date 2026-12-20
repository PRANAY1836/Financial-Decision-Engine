"""Data access for ``app.purchase_scenarios`` (Milestone 8).

Insert, read and update only (never delete). Lists follow
``ix_purchase_scenarios_user_id_created_at``: ``created_at DESC, id DESC``.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import func, insert, select, update
from sqlalchemy.orm import Session

from app.models.purchase_scenario import PurchaseScenario


class PurchaseScenarioRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def create(self, user_id: UUID, values: dict[str, Any]) -> PurchaseScenario:
        statement = (
            insert(PurchaseScenario).values(user_id=user_id, **values).returning(PurchaseScenario)
        )
        return self._session.execute(statement).scalar_one()

    def get(self, user_id: UUID, scenario_id: UUID) -> PurchaseScenario | None:
        statement = select(PurchaseScenario).where(
            PurchaseScenario.user_id == user_id, PurchaseScenario.id == scenario_id
        )
        return self._session.execute(
            statement.execution_options(populate_existing=True)
        ).scalar_one_or_none()

    def list_for_user(self, user_id: UUID, *, include_archived: bool) -> list[PurchaseScenario]:
        statement = (
            select(PurchaseScenario)
            .where(PurchaseScenario.user_id == user_id)
            .order_by(PurchaseScenario.created_at.desc(), PurchaseScenario.id.desc())
        )
        if not include_archived:
            statement = statement.where(PurchaseScenario.is_archived.is_(False))
        return list(
            self._session.execute(statement.execution_options(populate_existing=True)).scalars()
        )

    def archive(self, user_id: UUID, scenario_id: UUID) -> PurchaseScenario | None:
        """Set ``is_archived``; None when the scenario is missing or already archived."""
        statement = (
            update(PurchaseScenario)
            .where(
                PurchaseScenario.user_id == user_id,
                PurchaseScenario.id == scenario_id,
                PurchaseScenario.is_archived.is_(False),
            )
            .values(is_archived=True, updated_at=func.now())
            .returning(PurchaseScenario)
            .execution_options(synchronize_session=False, populate_existing=True)
        )
        return self._session.execute(statement).scalar_one_or_none()
