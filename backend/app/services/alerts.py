"""Financial Early Warning Alerts use case (Milestone 9): load, project, evaluate.

Read-only and computed on every request: no alert state is stored, nothing is
written. Everything is read inside the request's RLS-bound transaction (the
same one that checked ``ActiveProfile``). The projection is exactly the one
``GET /api/v1/sts`` computes for the same parameters
(:meth:`app.services.sts.StsService.load_inputs`, ``as_of`` from the service
clock, ``d0`` its local date in the profile timezone); ``horizon_days`` and
``income_certainty`` fall back to the profile, and the safety buffer is always
the profile's.

On top of the cash-flow inputs the engine gets this month's budgets (the
calendar month of ``d0``), the ledger rows for budget spend and for the
duplicate check (non-transfer rows on the accounts of the pending
occurrences, dated from the earliest expected date minus
:data:`~app.domain.alerts.MATCH_WINDOW_DAYS` to the latest plus the same),
which of those rows are already linked to an occurrence, and the pending
occurrences' categories.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from sqlalchemy.orm import Session

from app.domain.alerts import MATCH_WINDOW_DAYS, AlertInputs, AlertsReport, evaluate_alerts
from app.domain.cashflow import CashflowInputs, IncomeCertaintyMode, Projection, project
from app.domain.sts import SafeToSpend, compute_sts
from app.models.user_profile import UserProfile
from app.repositories.alert_inputs import AlertInputRepository, LedgerScope
from app.services.sts import StsRequest, StsService, resolve_params


@dataclass(frozen=True, slots=True)
class AlertsRequest:
    horizon_days: int | None = None
    income_certainty: IncomeCertaintyMode | None = None


@dataclass(frozen=True, slots=True)
class AlertsResult:
    projection: Projection
    sts: SafeToSpend
    report: AlertsReport


class AlertsService:
    def __init__(self, session: Session) -> None:
        self._sts = StsService(session)
        self._inputs = AlertInputRepository(session)

    def load_alert_inputs(
        self, user_id: UUID, projection: Projection, inputs: CashflowInputs
    ) -> AlertInputs:
        d0 = projection.d0
        month_start = d0.replace(day=1)
        budgets = self._inputs.budgets(user_id, month_start)
        pending = [o for o in inputs.occurrences if o.status == "PENDING"]
        window = timedelta(days=MATCH_WINDOW_DAYS)
        expected = [o.expected_date for o in pending]
        scope = LedgerScope(
            budget_category_ids=sorted({b.category_id for b in budgets}),
            month_start=month_start,
            d0=d0,
            match_account_ids=sorted({o.account_id for o in pending}),
            match_from=min(expected) - window if expected else None,
            match_to=max(expected) + window if expected else None,
        )
        ledger = self._inputs.ledger_transactions(user_id, scope)
        return AlertInputs(
            budgets=budgets,
            ledger_transactions=ledger,
            matched_transaction_ids=self._inputs.matched_transaction_ids(
                user_id, [t.id for t in ledger]
            ),
            occurrence_category_ids=self._inputs.occurrence_category_ids(
                user_id, [o.id for o in pending]
            ),
        )

    def report(self, user_id: UUID, profile: UserProfile, request: AlertsRequest) -> AlertsResult:
        params = resolve_params(
            profile,
            StsRequest(
                horizon_days=request.horizon_days, income_certainty=request.income_certainty
            ),
        )
        inputs = self._sts.load_inputs(user_id, params)
        projection = project(inputs, params)
        sts = compute_sts(projection)
        extra = self.load_alert_inputs(user_id, projection, inputs)
        return AlertsResult(
            projection=projection,
            sts=sts,
            report=evaluate_alerts(projection, sts, inputs, extra),
        )
