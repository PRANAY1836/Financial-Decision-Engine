"""Request and response models for ``GET /api/v1/sts`` (Milestone 7).

Every amount is a two-decimal string (``"12500.50"``, never a JSON number);
every timestamp is UTC (``...Z``); dates are ``YYYY-MM-DD``. Projected
amounts are sums, so they are not bounded by ``NUMERIC(14,2)`` and may be
negative.
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, WithJsonSchema

from app.api.v1.schemas.common import UtcDateTime
from app.api.v1.schemas.money import NonNegativeInrAmount, format_inr
from app.domain.cashflow import AccountProjection, CurvePoint, FlowItem
from app.domain.sts import HorizonCliff
from app.services.sts import StsReport, StsRequest

IncomeCertaintyMode = Literal["CONFIRMED_ONLY", "INCLUDE_ESTIMATED"]
FreshnessStatus = Literal["FRESH", "WARNING", "CRITICAL", "MISSING"]
DriverKind = Literal["SCHEDULED_EXPENSE", "FUTURE_TRANSACTION", "MANUAL_SETTLEMENT", "EARMARK"]

# Output only: a signed, unbounded projected amount rendered with two decimals.
ProjectedInr = Annotated[
    Decimal,
    PlainSerializer(format_inr, return_type=str, when_used="always"),
    WithJsonSchema(
        {"type": "string", "pattern": r"^-?\d+\.\d{2}$", "examples": ["12500.50"]},
        mode="serialization",
    ),
]


class StsQuery(BaseModel):
    """Query parameters; each one omitted falls back to the caller's profile."""

    model_config = ConfigDict(extra="forbid")

    horizon_days: int | None = Field(default=None, ge=1, le=365)
    income_certainty: IncomeCertaintyMode | None = None
    safety_buffer_inr: NonNegativeInrAmount | None = None

    def to_request(self) -> StsRequest:
        return StsRequest(
            horizon_days=self.horizon_days,
            income_certainty=self.income_certainty,
            safety_buffer_inr=self.safety_buffer_inr,
        )


class CurvePointResponse(BaseModel):
    date: date
    opening_liquid_inr: ProjectedInr
    outflows_inr: ProjectedInr
    inflows_inr: ProjectedInr
    trough_liquid_inr: ProjectedInr
    closing_liquid_inr: ProjectedInr
    earmarked_cumulative_inr: ProjectedInr
    trough_unencumbered_inr: ProjectedInr
    closing_unencumbered_inr: ProjectedInr
    same_day_collision: bool

    @classmethod
    def from_point(cls, point: CurvePoint) -> CurvePointResponse:
        return cls(
            date=point.date,
            opening_liquid_inr=point.opening_liquid_inr,
            outflows_inr=point.outflows_inr,
            inflows_inr=point.inflows_inr,
            trough_liquid_inr=point.trough_liquid_inr,
            closing_liquid_inr=point.closing_liquid_inr,
            earmarked_cumulative_inr=point.earmarked_cumulative_inr,
            trough_unencumbered_inr=point.trough_unencumbered_inr,
            closing_unencumbered_inr=point.closing_unencumbered_inr,
            same_day_collision=point.same_day_collision,
        )


class BindingDriverResponse(BaseModel):
    kind: DriverKind
    source_id: UUID
    account_id: UUID | None
    title: str
    date: date
    amount_inr: ProjectedInr
    is_overdue: bool

    @classmethod
    def from_item(cls, item: FlowItem) -> BindingDriverResponse:
        return cls(
            kind=item.kind,
            source_id=item.source_id,
            account_id=item.account_id,
            title=item.title,
            date=item.date,
            amount_inr=item.amount_inr,
            is_overdue=item.is_overdue,
        )


class HorizonCliffResponse(BaseModel):
    triggered: bool
    lookahead_days: int
    lookahead_start_date: date
    lookahead_end_date: date
    lookahead_min_unencumbered_inr: ProjectedInr
    cliff_date: date | None
    projected_unencumbered_after_sts_inr: ProjectedInr
    cliff_safe_sts_inr: ProjectedInr

    @classmethod
    def from_cliff(cls, cliff: HorizonCliff) -> HorizonCliffResponse:
        return cls(
            triggered=cliff.triggered,
            lookahead_days=cliff.lookahead_days,
            lookahead_start_date=cliff.lookahead_start_date,
            lookahead_end_date=cliff.lookahead_end_date,
            lookahead_min_unencumbered_inr=cliff.lookahead_min_unencumbered_inr,
            cliff_date=cliff.cliff_date,
            projected_unencumbered_after_sts_inr=cliff.projected_unencumbered_after_sts_inr,
            cliff_safe_sts_inr=cliff.cliff_safe_sts_inr,
        )


class AccountSummaryResponse(BaseModel):
    account_id: UUID
    name: str
    account_type: str
    current_liquid_balance_inr: ProjectedInr
    freshness_status: FreshnessStatus
    snapshot_age_days: int | None
    missing_snapshot: bool
    anchor_snapshot_id: UUID | None
    min_projected_liquid_balance_inr: ProjectedInr
    min_balance_date: date
    has_account_shortfall: bool
    ambiguous_same_day_txn_ids: list[UUID]

    @classmethod
    def from_account(cls, account: AccountProjection) -> AccountSummaryResponse:
        return cls(
            account_id=account.account_id,
            name=account.name,
            account_type=account.account_type,
            current_liquid_balance_inr=account.current_liquid_balance_inr,
            freshness_status=account.freshness_status,
            snapshot_age_days=account.snapshot_age_days,
            missing_snapshot=account.missing_snapshot,
            anchor_snapshot_id=account.anchor_snapshot_id,
            min_projected_liquid_balance_inr=account.min_projected_liquid_balance_inr,
            min_balance_date=account.min_balance_date,
            has_account_shortfall=account.has_account_shortfall,
            ambiguous_same_day_txn_ids=list(account.ambiguous_same_day_txn_ids),
        )


class WarningsSummaryResponse(BaseModel):
    missing_snapshot_count: int
    stale_warning_count: int
    stale_critical_count: int
    overdue_expense_count: int
    severely_overdue_expense_count: int
    overdue_income_count: int
    same_day_collision_count: int
    ambiguous_same_day_txn_count: int
    account_shortfall_count: int


class StsResponse(BaseModel):
    # Parameters actually used.
    as_of: UtcDateTime
    d0: date
    timezone: str
    horizon_days: int
    income_certainty: IncomeCertaintyMode
    includes_estimated_income: bool
    safety_buffer_inr: ProjectedInr
    # Headline numbers.
    safe_to_spend_inr: ProjectedInr
    current_liquid_balance_inr: ProjectedInr
    current_unencumbered_balance_inr: ProjectedInr
    total_earmarked_inr: ProjectedInr
    earmarked_through_horizon_inr: ProjectedInr
    min_liquid_balance_inr: ProjectedInr
    min_liquid_balance_date: date
    min_unencumbered_balance_inr: ProjectedInr
    binding_trough_date: date
    binding_drivers: list[BindingDriverResponse]
    horizon_cliff: HorizonCliffResponse
    account_summaries: list[AccountSummaryResponse]
    warnings_summary: WarningsSummaryResponse
    daily_curve: list[CurvePointResponse]
    lookahead_curve: list[CurvePointResponse]

    @classmethod
    def from_report(cls, report: StsReport) -> StsResponse:
        projection, sts, params = report.projection, report.sts, report.projection.params
        first = projection.points[0]
        horizon_end = projection.horizon_points[-1]
        return cls(
            as_of=params.as_of,
            d0=projection.d0,
            timezone=params.profile_timezone,
            horizon_days=params.horizon_days,
            income_certainty=params.income_certainty,
            includes_estimated_income=projection.includes_estimated_income,
            safety_buffer_inr=params.safety_buffer_inr,
            safe_to_spend_inr=sts.safe_to_spend_inr,
            current_liquid_balance_inr=first.opening_liquid_inr,
            current_unencumbered_balance_inr=(
                first.opening_liquid_inr - first.earmarked_cumulative_inr
            ),
            total_earmarked_inr=first.earmarked_cumulative_inr,
            earmarked_through_horizon_inr=horizon_end.earmarked_cumulative_inr,
            min_liquid_balance_inr=sts.min_liquid_balance_inr,
            min_liquid_balance_date=sts.min_liquid_date,
            min_unencumbered_balance_inr=sts.min_unencumbered_balance_inr,
            binding_trough_date=sts.binding_trough_date,
            binding_drivers=[BindingDriverResponse.from_item(i) for i in sts.binding_drivers],
            horizon_cliff=HorizonCliffResponse.from_cliff(sts.horizon_cliff),
            account_summaries=[AccountSummaryResponse.from_account(a) for a in projection.accounts],
            warnings_summary=WarningsSummaryResponse(**asdict(report.warnings)),
            daily_curve=[CurvePointResponse.from_point(p) for p in projection.horizon_points],
            lookahead_curve=[CurvePointResponse.from_point(p) for p in projection.lookahead_points],
        )
