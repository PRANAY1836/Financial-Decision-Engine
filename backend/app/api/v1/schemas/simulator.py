"""Request and response models for ``/api/v1/simulator`` (Milestone 8).

Every amount is a two-decimal string (never a JSON number); the annual interest
rate is a decimal string with at most 3 decimals (rendered with exactly 3);
timestamps are UTC (``...Z``); dates are ``YYYY-MM-DD``. Projected amounts are
sums, so they are not bounded by ``NUMERIC(14,2)`` and may be negative.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal, cast
from uuid import UUID

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainSerializer,
    StringConstraints,
    WithJsonSchema,
    field_validator,
    model_validator,
)

from app.api.v1.schemas.common import UtcDateTime
from app.api.v1.schemas.money import NonNegativeInrAmount, PositiveInrAmount
from app.api.v1.schemas.profile import HorizonDays
from app.api.v1.schemas.sts import HorizonCliffResponse, IncomeCertaintyMode, ProjectedInr
from app.api.v1.schemas.transactions import Title, TxnDate
from app.domain.cashflow import CurvePoint, Projection
from app.domain.emi import EmiInstallment, EmiTerms
from app.domain.simulator import (
    DelayedPurchase,
    EmiPlan,
    InstallmentWindow,
    PlanOutcome,
    SimulationStatus,
)
from app.models.purchase_scenario import PurchaseScenario
from app.services.simulator import Evaluation, NewScenario, ScenarioInputs, emi_terms_of

EmiModeName = Literal["REDUCING_BALANCE", "FLAT_RATE", "NO_COST_EMI"]
ScenarioNotes = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]
TenureMonths = Annotated[int, Field(strict=True, ge=1, le=120)]

_PLAIN_DECIMAL = re.compile(r"^\d+(?:\.\d+)?$")
_RATE_PLACES = Decimal("0.001")


def format_rate(value: Decimal) -> str:
    """Exactly three decimals (``"15.000"``)."""
    return f"{value.quantize(_RATE_PLACES):.3f}"


def _parse_rate(value: Any) -> Any:
    if isinstance(value, bool | float):
        raise ValueError('must be a decimal string such as "15.5", not a JSON number')
    if isinstance(value, str):
        text = value.strip()
        if not _PLAIN_DECIMAL.fullmatch(text):
            raise ValueError('must be a plain decimal string such as "15.5"')
        return Decimal(text)
    return value


# Annual interest rate in percent: 0..100 with at most 3 decimals (NUMERIC(6,3)).
RatePct = Annotated[
    Decimal,
    BeforeValidator(_parse_rate),
    Field(ge=0, le=100, max_digits=6, decimal_places=3, allow_inf_nan=False),
    WithJsonSchema(
        {"type": "string", "pattern": r"^\d{1,3}(\.\d{1,3})?$", "examples": ["15.5"]},
        mode="validation",
    ),
    PlainSerializer(format_rate, return_type=str, when_used="always"),
    WithJsonSchema(
        {"type": "string", "pattern": r"^\d{1,3}\.\d{3}$", "examples": ["15.500"]},
        mode="serialization",
    ),
]


def _blank_is_none(value: str | None) -> str | None:
    return value or None


# --- requests --------------------------------------------------------------------------------


class EmiTermsBody(BaseModel):
    """Hypothetical EMI terms (also returned as they were applied or saved)."""

    model_config = ConfigDict(extra="forbid")

    mode: EmiModeName
    tenure_months: TenureMonths
    annual_interest_rate_pct: RatePct
    down_payment_inr: NonNegativeInrAmount = Decimal("0.00")
    processing_fee_inr: NonNegativeInrAmount = Decimal("0.00")
    apply_gst_on_interest: bool = False

    def to_terms(self) -> EmiTerms:
        return EmiTerms(
            mode=self.mode,
            tenure_months=self.tenure_months,
            annual_interest_rate_pct=self.annual_interest_rate_pct,
            down_payment_inr=self.down_payment_inr,
            processing_fee_inr=self.processing_fee_inr,
            apply_gst_on_interest=self.apply_gst_on_interest,
        )

    @classmethod
    def from_terms(cls, terms: EmiTerms) -> EmiTermsBody:
        return cls(
            mode=terms.mode,
            tenure_months=terms.tenure_months,
            annual_interest_rate_pct=terms.annual_interest_rate_pct,
            down_payment_inr=terms.down_payment_inr,
            processing_fee_inr=terms.processing_fee_inr,
            apply_gst_on_interest=terms.apply_gst_on_interest,
        )


class SimulationRequest(BaseModel):
    """``POST /simulator/evaluate``: omitted horizon / certainty use the profile defaults."""

    model_config = ConfigDict(extra="forbid")

    purchase_amount_inr: PositiveInrAmount
    target_date: TxnDate
    horizon_days: HorizonDays | None = None
    income_certainty: IncomeCertaintyMode | None = None
    emi: EmiTermsBody | None = None

    @model_validator(mode="after")
    def _down_payment_below_price(self) -> SimulationRequest:
        if self.emi is not None and self.emi.down_payment_inr >= self.purchase_amount_inr:
            raise ValueError("emi.down_payment_inr must be below purchase_amount_inr")
        return self

    def to_inputs(self) -> ScenarioInputs:
        return ScenarioInputs(
            purchase_amount_inr=self.purchase_amount_inr,
            target_date=self.target_date,
            horizon_days=self.horizon_days,
            income_certainty=self.income_certainty,
            emi=None if self.emi is None else self.emi.to_terms(),
        )


class ScenarioCreate(SimulationRequest):
    """``POST /simulator/scenarios``: the evaluation inputs plus a title and notes."""

    title: Title
    notes: ScenarioNotes | None = None

    _notes = field_validator("notes")(_blank_is_none)

    def to_new(self) -> NewScenario:
        return NewScenario(title=self.title, inputs=self.to_inputs(), notes=self.notes)


# --- saved scenarios -------------------------------------------------------------------------


class ScenarioResponse(BaseModel):
    id: UUID
    title: str
    purchase_amount_inr: PositiveInrAmount
    target_date: date
    horizon_days: int
    income_certainty: IncomeCertaintyMode
    emi: EmiTermsBody | None
    notes: str | None
    is_archived: bool
    created_at: UtcDateTime
    updated_at: UtcDateTime

    @classmethod
    def from_row(cls, row: PurchaseScenario) -> ScenarioResponse:
        terms = emi_terms_of(row)
        return cls(
            id=row.id,
            title=row.title,
            purchase_amount_inr=row.purchase_amount_inr,
            target_date=row.target_date,
            horizon_days=row.horizon_days,
            income_certainty=cast(IncomeCertaintyMode, row.income_certainty),  # CHECK-constrained
            emi=None if terms is None else EmiTermsBody.from_terms(terms),
            notes=row.notes,
            is_archived=row.is_archived,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )


# --- evaluation ------------------------------------------------------------------------------


class SimulatedPointResponse(BaseModel):
    """One day of a curve: the intraday troughs (outflows counted before inflows)."""

    date: date
    trough_liquid_inr: ProjectedInr
    trough_unencumbered_inr: ProjectedInr
    same_day_collision: bool

    @classmethod
    def from_point(cls, point: CurvePoint) -> SimulatedPointResponse:
        return cls(
            date=point.date,
            trough_liquid_inr=point.trough_liquid_inr,
            trough_unencumbered_inr=point.trough_unencumbered_inr,
            same_day_collision=point.same_day_collision,
        )


def _curves(projection: Projection) -> dict[str, list[SimulatedPointResponse]]:
    return {
        "daily_curve": [SimulatedPointResponse.from_point(p) for p in projection.horizon_points],
        "lookahead_curve": [
            SimulatedPointResponse.from_point(p) for p in projection.lookahead_points
        ],
    }


def _metrics(outcome: PlanOutcome) -> dict[str, Any]:
    sts = outcome.sts
    return {
        "min_liquid_balance_inr": sts.min_liquid_balance_inr,
        "min_liquid_balance_date": sts.min_liquid_date,
        "min_unencumbered_balance_inr": sts.min_unencumbered_balance_inr,
        "binding_trough_date": sts.binding_trough_date,
        "breaches_buffer": outcome.breaches_buffer,
        "horizon_cliff": HorizonCliffResponse.from_cliff(sts.horizon_cliff),
        "status": outcome.status,
        **_curves(outcome.projection),
    }


class _OutcomeResponse(BaseModel):
    min_liquid_balance_inr: ProjectedInr
    min_liquid_balance_date: date
    min_unencumbered_balance_inr: ProjectedInr
    binding_trough_date: date
    breaches_buffer: bool
    horizon_cliff: HorizonCliffResponse
    status: SimulationStatus
    daily_curve: list[SimulatedPointResponse]
    lookahead_curve: list[SimulatedPointResponse]


class BaselineResponse(_OutcomeResponse):
    """The plan without the purchase (Milestone 7 Safe-to-Spend)."""

    safe_to_spend_inr: ProjectedInr
    has_shortfall: bool

    @classmethod
    def from_outcome(cls, outcome: PlanOutcome) -> BaselineResponse:
        return cls(
            safe_to_spend_inr=outcome.sts.safe_to_spend_inr,
            has_shortfall=outcome.causes_shortfall,
            **_metrics(outcome),
        )


class PurchaseImpactResponse(_OutcomeResponse):
    """The plan with the whole amount paid in cash on ``purchase_date``."""

    purchase_date: date
    post_purchase_sts_inr: ProjectedInr
    causes_shortfall: bool

    @classmethod
    def from_outcome(cls, purchase_date: date, outcome: PlanOutcome) -> PurchaseImpactResponse:
        return cls(
            purchase_date=purchase_date,
            post_purchase_sts_inr=outcome.sts.safe_to_spend_inr,
            causes_shortfall=outcome.causes_shortfall,
            **_metrics(outcome),
        )


class DelayedPurchaseResponse(BaseModel):
    requested_date: date
    earliest_safe_date: date | None
    delay_days: int | None
    impact: PurchaseImpactResponse | None  # null: not safe within the horizon

    @classmethod
    def from_delayed(cls, requested: date, delayed: DelayedPurchase) -> DelayedPurchaseResponse:
        impact = None
        if delayed.earliest_safe_date is not None and delayed.outcome is not None:
            impact = PurchaseImpactResponse.from_outcome(
                delayed.earliest_safe_date, delayed.outcome
            )
        return cls(
            requested_date=requested,
            earliest_safe_date=delayed.earliest_safe_date,
            delay_days=delayed.delay_days,
            impact=impact,
        )


class InstallmentResponse(BaseModel):
    number: int
    due_date: date
    window: InstallmentWindow  # HORIZON / LOOKAHEAD: in the liquidity overlay; BEYOND: not
    opening_principal_inr: ProjectedInr
    principal_inr: ProjectedInr
    interest_inr: ProjectedInr
    installment_inr: ProjectedInr
    gst_inr: ProjectedInr
    total_payment_inr: ProjectedInr
    closing_principal_inr: ProjectedInr

    @classmethod
    def from_installment(
        cls, item: EmiInstallment, window: InstallmentWindow
    ) -> InstallmentResponse:
        return cls(
            number=item.number,
            due_date=item.due_date,
            window=window,
            opening_principal_inr=item.opening_principal_inr,
            principal_inr=item.principal_inr,
            interest_inr=item.interest_inr,
            installment_inr=item.installment_inr,
            gst_inr=item.gst_inr,
            total_payment_inr=item.total_payment_inr,
            closing_principal_inr=item.closing_principal_inr,
        )


class EmiLoanResponse(BaseModel):
    """The full amortisation (up to 120 months), independent of the planning horizon."""

    financed_principal_inr: ProjectedInr
    subvention_discount_inr: ProjectedInr
    monthly_installment_inr: ProjectedInr
    installment_count: int
    first_due_date: date
    last_due_date: date
    total_installments_inr: ProjectedInr
    total_interest_inr: ProjectedInr
    total_gst_inr: ProjectedInr
    total_outlay_inr: ProjectedInr
    extra_cost_over_cash_inr: ProjectedInr
    schedule: list[InstallmentResponse]

    @classmethod
    def from_plan(cls, plan: EmiPlan) -> EmiLoanResponse:
        schedule = plan.schedule
        return cls(
            financed_principal_inr=schedule.financed_principal_inr,
            subvention_discount_inr=schedule.subvention_discount_inr,
            monthly_installment_inr=schedule.monthly_installment_inr,
            installment_count=len(schedule.installments),
            first_due_date=schedule.first_due_date,
            last_due_date=schedule.last_due_date,
            total_installments_inr=schedule.total_installments_inr,
            total_interest_inr=schedule.total_interest_inr,
            total_gst_inr=schedule.total_gst_inr,
            total_outlay_inr=schedule.total_outlay_inr,
            extra_cost_over_cash_inr=schedule.extra_cost_over_cash_inr,
            schedule=[
                InstallmentResponse.from_installment(item, window)
                for item, window in zip(
                    schedule.installments, plan.installment_windows, strict=True
                )
            ],
        )


class EmiLiquidityResponse(_OutcomeResponse):
    """The bounded overlay: upfront payment and instalments due by ``d0 + lookahead``."""

    upfront_outflow_inr: ProjectedInr
    installments_in_horizon_count: int
    installments_in_lookahead_count: int
    installments_beyond_window_count: int
    post_emi_sts_inr: ProjectedInr
    causes_shortfall: bool

    @classmethod
    def from_plan(cls, plan: EmiPlan) -> EmiLiquidityResponse:
        return cls(
            upfront_outflow_inr=plan.upfront_outflow_inr,
            installments_in_horizon_count=plan.installments_in_horizon_count,
            installments_in_lookahead_count=plan.installments_in_lookahead_count,
            installments_beyond_window_count=plan.installments_beyond_window_count,
            post_emi_sts_inr=plan.outcome.sts.safe_to_spend_inr,
            causes_shortfall=plan.outcome.causes_shortfall,
            **_metrics(plan.outcome),
        )


class EmiResponse(BaseModel):
    terms: EmiTermsBody
    loan: EmiLoanResponse
    liquidity: EmiLiquidityResponse

    @classmethod
    def from_plan(cls, plan: EmiPlan) -> EmiResponse:
        return cls(
            terms=EmiTermsBody.from_terms(plan.schedule.terms),
            loan=EmiLoanResponse.from_plan(plan),
            liquidity=EmiLiquidityResponse.from_plan(plan),
        )


class SimulationResponse(BaseModel):
    # Parameters actually used.
    scenario_id: UUID | None
    as_of: UtcDateTime
    d0: date
    timezone: str
    horizon_days: int
    horizon_end_date: date
    lookahead_end_date: date
    income_certainty: IncomeCertaintyMode
    includes_estimated_income: bool
    safety_buffer_inr: ProjectedInr
    purchase_amount_inr: ProjectedInr
    target_date: date
    # The three ways of paying, beside the baseline.
    baseline: BaselineResponse
    cash_now: PurchaseImpactResponse
    delayed_purchase: DelayedPurchaseResponse
    emi: EmiResponse | None

    @classmethod
    def from_evaluation(cls, evaluation: Evaluation) -> SimulationResponse:
        simulation = evaluation.simulation
        projection = simulation.baseline.projection
        params, purchase = projection.params, simulation.purchase
        return cls(
            scenario_id=evaluation.scenario_id,
            as_of=params.as_of,
            d0=projection.d0,
            timezone=params.profile_timezone,
            horizon_days=params.horizon_days,
            horizon_end_date=projection.horizon_points[-1].date,
            lookahead_end_date=projection.points[-1].date,
            income_certainty=params.income_certainty,
            includes_estimated_income=projection.includes_estimated_income,
            safety_buffer_inr=params.safety_buffer_inr,
            purchase_amount_inr=purchase.amount_inr,
            target_date=purchase.target_date,
            baseline=BaselineResponse.from_outcome(simulation.baseline),
            cash_now=PurchaseImpactResponse.from_outcome(purchase.target_date, simulation.cash_now),
            delayed_purchase=DelayedPurchaseResponse.from_delayed(
                purchase.target_date, simulation.delayed
            ),
            emi=None if simulation.emi is None else EmiResponse.from_plan(simulation.emi),
        )
