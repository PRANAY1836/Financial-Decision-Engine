"""Request and response models for ``GET /api/v1/alerts`` (Milestone 9).

Every amount is a two-decimal string (never a JSON number); every timestamp
is UTC (``...Z``); dates are ``YYYY-MM-DD``.

Evidence items are ``{"key", "kind", "value"}``. ``kind`` says how to read
``value``: ``INR`` and ``PERCENT`` are two-decimal strings (``"-1250.00"``,
``"82.50"``), ``DATE`` is ``YYYY-MM-DD``, ``MONTH`` is ``YYYY-MM``, ``INT`` is
a JSON integer, ``BOOL`` a JSON boolean, ``TEXT`` and ``ID`` are strings (an
``ID`` is a UUID). Any value may be ``null`` (for example the age of a
snapshot that does not exist).

``summary`` always counts every alert for the requested horizon and income
certainty; the optional ``severity`` and ``category`` filters only narrow
``alerts``, whose length is ``filtered_count``.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from app.api.v1.schemas.common import UtcDateTime
from app.api.v1.schemas.money import format_inr
from app.api.v1.schemas.sts import IncomeCertaintyMode, ProjectedInr
from app.domain.alerts import Alert, AlertCategory, AlertSeverity, Evidence, EvidenceKind
from app.services.alerts import AlertsRequest, AlertsResult

EvidenceJson = str | int | bool | None


class AlertsQuery(BaseModel):
    """Query parameters; ``horizon_days`` and ``income_certainty`` fall back to the profile."""

    model_config = ConfigDict(extra="forbid")

    horizon_days: int | None = Field(default=None, ge=1, le=365)
    income_certainty: IncomeCertaintyMode | None = None
    severity: AlertSeverity | None = None
    category: AlertCategory | None = None

    def to_request(self) -> AlertsRequest:
        return AlertsRequest(horizon_days=self.horizon_days, income_certainty=self.income_certainty)


def evidence_json(item: Evidence) -> EvidenceJson:
    value = item.value
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, Decimal):
        return format_inr(value)
    if isinstance(value, date):
        return f"{value.year:04d}-{value.month:02d}" if item.kind == "MONTH" else value.isoformat()
    if isinstance(value, int):
        return value
    return str(value)


class EvidenceResponse(BaseModel):
    key: str
    kind: EvidenceKind
    value: EvidenceJson

    @classmethod
    def from_evidence(cls, item: Evidence) -> EvidenceResponse:
        return cls(key=item.key, kind=item.kind, value=evidence_json(item))


class AlertResponse(BaseModel):
    alert_key: str
    category: AlertCategory
    severity: AlertSeverity
    title: str
    explanation: str
    action_hint: str
    relevant_date: date | None
    amount_inr: ProjectedInr | None
    evidence: list[EvidenceResponse]

    @classmethod
    def from_alert(cls, alert: Alert) -> AlertResponse:
        return cls(
            alert_key=alert.alert_key,
            category=alert.category,
            severity=alert.severity,
            title=alert.title,
            explanation=alert.explanation,
            action_hint=alert.action_hint,
            relevant_date=alert.relevant_date,
            amount_inr=alert.amount_inr,
            evidence=[EvidenceResponse.from_evidence(item) for item in alert.evidence],
        )


class AlertsSummaryResponse(BaseModel):
    total_count: int
    critical_count: int
    warning_count: int
    info_count: int
    by_category: dict[AlertCategory, int]


class AlertsResponse(BaseModel):
    # Parameters actually used.
    as_of: UtcDateTime
    d0: date
    timezone: str
    horizon_days: int
    horizon_end_date: date
    income_certainty: IncomeCertaintyMode
    includes_estimated_income: bool
    safety_buffer_inr: ProjectedInr
    severity_filter: AlertSeverity | None
    category_filter: AlertCategory | None
    # Counts over every alert (unfiltered), then the filtered list.
    summary: AlertsSummaryResponse
    filtered_count: int
    alerts: list[AlertResponse]

    @classmethod
    def from_result(
        cls,
        result: AlertsResult,
        *,
        severity: AlertSeverity | None,
        category: AlertCategory | None,
    ) -> AlertsResponse:
        projection, params = result.projection, result.projection.params
        summary = result.report.summary
        shown = result.report.filtered(severity=severity, category=category)
        return cls(
            as_of=params.as_of,
            d0=projection.d0,
            timezone=params.profile_timezone,
            horizon_days=params.horizon_days,
            horizon_end_date=projection.horizon_points[-1].date,
            income_certainty=params.income_certainty,
            includes_estimated_income=projection.includes_estimated_income,
            safety_buffer_inr=params.safety_buffer_inr,
            severity_filter=severity,
            category_filter=category,
            summary=AlertsSummaryResponse(
                total_count=summary.total_count,
                critical_count=summary.critical_count,
                warning_count=summary.warning_count,
                info_count=summary.info_count,
                by_category=dict(summary.by_category),
            ),
            filtered_count=len(shown),
            alerts=[AlertResponse.from_alert(alert) for alert in shown],
        )
