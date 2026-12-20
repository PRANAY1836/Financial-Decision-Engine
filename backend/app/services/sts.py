"""Safe-to-Spend use case (Milestone 7): load the caller's rows, run the pure engine.

Read-only. Everything is read inside the request's RLS-bound transaction (the
same one that checked ``ActiveProfile``). ``as_of`` is the service clock
(``app.services.clock.utcnow``); ``d0`` is its local date in the profile
timezone. Parameters not given in the query fall back to the profile:
``default_horizon_days``, ``default_income_certainty``, ``safety_buffer_inr``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from typing import cast
from uuid import UUID

from sqlalchemy.orm import Session

from app.domain.cashflow import (
    CashflowInputs,
    IncomeCertaintyMode,
    Projection,
    ProjectionParams,
    local_d0,
    lookahead_end_day,
    project,
)
from app.domain.sts import SafeToSpend, WarningsSummary, compute_sts, summarize_warnings
from app.models.user_profile import UserProfile
from app.repositories.cashflow_inputs import CashflowInputRepository
from app.services import clock


@dataclass(frozen=True, slots=True)
class StsRequest:
    horizon_days: int | None = None
    income_certainty: IncomeCertaintyMode | None = None
    safety_buffer_inr: Decimal | None = None


@dataclass(frozen=True, slots=True)
class StsReport:
    projection: Projection
    sts: SafeToSpend
    warnings: WarningsSummary


def resolve_params(profile: UserProfile, request: StsRequest) -> ProjectionParams:
    # The profile column is CHECK-constrained; ProjectionParams validates it again.
    certainty = request.income_certainty or cast(
        IncomeCertaintyMode, profile.default_income_certainty
    )
    return ProjectionParams(
        as_of=clock.utcnow(),
        profile_timezone=profile.timezone,
        horizon_days=request.horizon_days or profile.default_horizon_days,
        income_certainty=certainty,
        safety_buffer_inr=(
            profile.safety_buffer_inr
            if request.safety_buffer_inr is None
            else request.safety_buffer_inr
        ),
    )


class StsService:
    def __init__(self, session: Session) -> None:
        self._inputs = CashflowInputRepository(session)

    def load_inputs(self, user_id: UUID, params: ProjectionParams) -> CashflowInputs:
        through = local_d0(params.as_of, params.profile_timezone) + timedelta(
            days=lookahead_end_day(params.horizon_days)
        )
        accounts = self._inputs.active_accounts(user_id)
        anchors = self._inputs.anchors(user_id, [a.id for a in accounts], params.as_of)
        decisions = self._inputs.decisions(
            user_id, [anchor.id for anchor in anchors.values() if anchor is not None]
        )
        return CashflowInputs(
            accounts=accounts,
            snapshots=[anchor for anchor in anchors.values() if anchor is not None],
            transactions=self._inputs.transactions(
                user_id, anchors, [d.transaction_id for d in decisions], through
            ),
            decisions=decisions,
            occurrences=self._inputs.occurrences(user_id, anchors, through),
            earmarks=self._inputs.earmarks(user_id, through),
        )

    def report(self, user_id: UUID, profile: UserProfile, request: StsRequest) -> StsReport:
        params = resolve_params(profile, request)
        projection = project(self.load_inputs(user_id, params), params)
        return StsReport(
            projection=projection,
            sts=compute_sts(projection),
            warnings=summarize_warnings(projection),
        )
