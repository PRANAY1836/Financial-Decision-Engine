"""Purchase Impact Simulator use cases (Milestone 8; ADR-0003, ADR-0010).

* Evaluating is read-only. The baseline is loaded exactly as for
  ``GET /api/v1/sts`` (:meth:`app.services.sts.StsService.load_inputs`, inside
  the request's RLS-bound transaction) and the pure engine
  (:mod:`app.domain.simulator`) runs on it. Nothing is written, not even when
  a saved scenario is evaluated.
* Parameters: ``horizon_days`` and ``income_certainty`` come from the request
  (or the saved scenario), else from the profile defaults; the safety buffer is
  always the profile's ``safety_buffer_inr``. ``as_of`` is the service clock
  and ``d0`` its local date in the profile timezone.
* ``target_date`` must be within ``d0 .. d0 + horizon_days`` when a scenario
  is evaluated or saved (422 TARGET_DATE_OUT_OF_RANGE). A saved scenario whose
  date has since passed can still be read and archived, not evaluated.
* Saved scenarios store only the inputs. Omitted ``horizon_days`` /
  ``income_certainty`` are resolved from the profile when saving, so a saved
  scenario keeps evaluating the same way after the profile changes. Archiving
  is idempotent; nothing is deleted; an archived scenario can still be read
  and evaluated.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Final, cast
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.domain.cashflow import IncomeCertaintyMode, ProjectionParams, local_d0, project
from app.domain.emi import EmiMode, EmiTerms
from app.domain.simulator import (
    Purchase,
    Simulation,
    TargetDateOutOfRangeError,
    check_target_date,
    simulate,
)
from app.models.purchase_scenario import PurchaseScenario
from app.models.user_profile import UserProfile
from app.repositories.purchase_scenarios import PurchaseScenarioRepository
from app.services.errors import not_found
from app.services.sts import StsRequest, StsService, resolve_params

TARGET_DATE_OUT_OF_RANGE: Final = "TARGET_DATE_OUT_OF_RANGE"


def require_target_date_in_window(params: ProjectionParams, target_date: date) -> None:
    """422 TARGET_DATE_OUT_OF_RANGE unless ``d0 <= target_date <= d0 + horizon_days``."""
    d0 = local_d0(params.as_of, params.profile_timezone)
    try:
        check_target_date(d0, params.horizon_days, target_date)
    except TargetDateOutOfRangeError:
        end = d0 + timedelta(days=params.horizon_days)
        raise AppError(
            status_code=422,
            code=TARGET_DATE_OUT_OF_RANGE,
            message=(
                f"target_date must be between {d0.isoformat()} (today) and {end.isoformat()} "
                f"(the end of the {params.horizon_days}-day horizon)."
            ),
        ) from None


@dataclass(frozen=True, slots=True)
class ScenarioInputs:
    purchase_amount_inr: Decimal
    target_date: date
    horizon_days: int | None = None  # None: the profile default
    income_certainty: IncomeCertaintyMode | None = None  # None: the profile default
    emi: EmiTerms | None = None


@dataclass(frozen=True, slots=True)
class NewScenario:
    title: str
    inputs: ScenarioInputs
    notes: str | None = None


@dataclass(frozen=True, slots=True)
class Evaluation:
    simulation: Simulation
    scenario_id: UUID | None = None


def emi_terms_of(row: PurchaseScenario) -> EmiTerms | None:
    """The stored EMI terms (the table's CHECK keeps the three columns set together)."""
    if row.emi_mode is None or row.tenure_months is None or row.annual_interest_rate_pct is None:
        return None
    return EmiTerms(
        mode=cast(EmiMode, row.emi_mode),
        tenure_months=row.tenure_months,
        annual_interest_rate_pct=row.annual_interest_rate_pct,
        down_payment_inr=row.down_payment_inr,
        processing_fee_inr=row.processing_fee_inr,
        apply_gst_on_interest=row.apply_gst_on_interest,
    )


def _inputs_of(row: PurchaseScenario) -> ScenarioInputs:
    return ScenarioInputs(
        purchase_amount_inr=row.purchase_amount_inr,
        target_date=row.target_date,
        horizon_days=row.horizon_days,
        income_certainty=cast(IncomeCertaintyMode, row.income_certainty),
        emi=emi_terms_of(row),
    )


class SimulatorService:
    def __init__(self, session: Session) -> None:
        self._sts = StsService(session)
        self._scenarios = PurchaseScenarioRepository(session)

    def _params(self, profile: UserProfile, inputs: ScenarioInputs) -> ProjectionParams:
        request = StsRequest(
            horizon_days=inputs.horizon_days, income_certainty=inputs.income_certainty
        )
        return resolve_params(profile, request)  # the buffer is always the profile's

    def evaluate(
        self,
        user_id: UUID,
        profile: UserProfile,
        inputs: ScenarioInputs,
        scenario_id: UUID | None = None,
    ) -> Evaluation:
        params = self._params(profile, inputs)
        require_target_date_in_window(params, inputs.target_date)  # before any query
        baseline = project(self._sts.load_inputs(user_id, params), params)
        purchase = Purchase(inputs.purchase_amount_inr, inputs.target_date, inputs.emi)
        return Evaluation(simulation=simulate(baseline, purchase), scenario_id=scenario_id)

    def create(self, user_id: UUID, profile: UserProfile, new: NewScenario) -> PurchaseScenario:
        inputs = new.inputs
        params = self._params(profile, inputs)
        require_target_date_in_window(params, inputs.target_date)
        values: dict[str, Any] = {
            "title": new.title,
            "purchase_amount_inr": inputs.purchase_amount_inr,
            "target_date": inputs.target_date,
            "horizon_days": params.horizon_days,
            "income_certainty": params.income_certainty,
            "notes": new.notes,
        }
        if inputs.emi is not None:
            values |= {
                "emi_mode": inputs.emi.mode,
                "down_payment_inr": inputs.emi.down_payment_inr,
                "tenure_months": inputs.emi.tenure_months,
                "annual_interest_rate_pct": inputs.emi.annual_interest_rate_pct,
                "processing_fee_inr": inputs.emi.processing_fee_inr,
                "apply_gst_on_interest": inputs.emi.apply_gst_on_interest,
            }
        return self._scenarios.create(user_id, values)

    def list_scenarios(self, user_id: UUID, *, include_archived: bool) -> list[PurchaseScenario]:
        return self._scenarios.list_for_user(user_id, include_archived=include_archived)

    def get(self, user_id: UUID, scenario_id: UUID) -> PurchaseScenario:
        scenario = self._scenarios.get(user_id, scenario_id)
        if scenario is None:
            raise not_found("Purchase scenario")
        return scenario

    def evaluate_saved(self, user_id: UUID, profile: UserProfile, scenario_id: UUID) -> Evaluation:
        scenario = self.get(user_id, scenario_id)
        return self.evaluate(user_id, profile, _inputs_of(scenario), scenario_id=scenario.id)

    def archive(self, user_id: UUID, scenario_id: UUID) -> PurchaseScenario:
        archived = self._scenarios.archive(user_id, scenario_id)
        return archived if archived is not None else self.get(user_id, scenario_id)
