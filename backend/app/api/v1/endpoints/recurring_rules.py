"""Recurring rules (Milestone 5; ADR-0004, ADR-0005).

Every route depends on ``ActiveProfile`` (401 / 403 ACCOUNT_DELETION_IN_PROGRESS)
and runs in one RLS-bound transaction. Unknown, malformed and other users'
ids all return 404 NOT_FOUND. POST and PATCH materialize the rule's PENDING
occurrences through ``d0 + 372`` days (``d0`` = today in the profile timezone).
"""

from __future__ import annotations

from fastapi import APIRouter, status

from app.api.deps import ActiveProfile, CurrentUser, RlsSession, parse_resource_id
from app.api.v1.schemas.recurring import (
    MaterializationSummary,
    RecurringRuleCreate,
    RecurringRuleResponse,
    RecurringRuleUpdate,
    RecurringRuleWriteResponse,
)
from app.models.recurring_rule import RecurringRule
from app.services.clock import local_today
from app.services.recurring_rules import (
    MaterializationResult,
    NewRecurringRule,
    RecurringRuleService,
)

router = APIRouter(prefix="/recurring-rules", tags=["recurring-rules"])

_AUTH_ERRORS: dict[int | str, dict[str, str]] = {
    401: {"description": "Missing or invalid bearer token (standard error envelope)"},
    403: {"description": "ACCOUNT_DELETION_IN_PROGRESS (standard error envelope)"},
    422: {"description": "VALIDATION_ERROR (standard error envelope)"},
}
_WRITE_ERRORS: dict[int | str, dict[str, str]] = {
    404: {"description": "NOT_FOUND: rule, account or category (standard error envelope)"},
    409: {"description": "ACCOUNT_ARCHIVED or CATEGORY_ARCHIVED (standard error envelope)"},
    422: {"description": "VALIDATION_ERROR or CATEGORY_KIND_MISMATCH (standard error envelope)"},
}


def _write_response(
    rule: RecurringRule, result: MaterializationResult
) -> RecurringRuleWriteResponse:
    base = RecurringRuleResponse.model_validate(rule)
    return RecurringRuleWriteResponse(
        **base.model_dump(),
        materialized=MaterializationSummary(
            created=result.created, updated=result.updated, skipped=result.skipped
        ),
    )


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=RecurringRuleWriteResponse,
    responses={**_AUTH_ERRORS, **_WRITE_ERRORS},
)
def create_rule(
    body: RecurringRuleCreate, user: CurrentUser, session: RlsSession, profile: ActiveProfile
) -> RecurringRuleWriteResponse:
    rule, result = RecurringRuleService(session).create(
        user.user_id,
        NewRecurringRule(
            account_id=body.account_id,
            title=body.title,
            rule_type=body.rule_type,
            amount_inr=body.amount_inr,
            cadence=body.cadence,
            anchor_date=body.anchor_date,
            category_id=body.category_id,
            certainty=body.certainty,
            end_date=body.end_date,
            note=body.note,
        ),
        today=local_today(profile.timezone),
    )
    return _write_response(rule, result)


@router.get("", response_model=list[RecurringRuleResponse], responses=_AUTH_ERRORS)
def list_rules(
    user: CurrentUser,
    session: RlsSession,
    _active: ActiveProfile,
    include_inactive: bool = False,
) -> list[RecurringRuleResponse]:
    rules = RecurringRuleService(session).list_for_user(
        user.user_id, include_inactive=include_inactive
    )
    return [RecurringRuleResponse.model_validate(r) for r in rules]


@router.get(
    "/{rule_id}",
    response_model=RecurringRuleResponse,
    responses={**_AUTH_ERRORS, 404: {"description": "NOT_FOUND (standard error envelope)"}},
)
def read_rule(
    rule_id: str, user: CurrentUser, session: RlsSession, _active: ActiveProfile
) -> RecurringRuleResponse:
    rule = RecurringRuleService(session).get(
        user.user_id, parse_resource_id(rule_id, "Recurring rule")
    )
    return RecurringRuleResponse.model_validate(rule)


@router.patch(
    "/{rule_id}",
    response_model=RecurringRuleWriteResponse,
    responses={**_AUTH_ERRORS, **_WRITE_ERRORS},
)
def update_rule(
    rule_id: str,
    body: RecurringRuleUpdate,
    user: CurrentUser,
    session: RlsSession,
    profile: ActiveProfile,
) -> RecurringRuleWriteResponse:
    rule, result = RecurringRuleService(session).update(
        user.user_id,
        parse_resource_id(rule_id, "Recurring rule"),
        body.changes(),
        today=local_today(profile.timezone),
    )
    return _write_response(rule, result)
