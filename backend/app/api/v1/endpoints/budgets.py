"""Monthly category budgets (Milestone 5).

Every route depends on ``ActiveProfile`` (401 / 403 ACCOUNT_DELETION_IN_PROGRESS)
and runs in one RLS-bound transaction. Unknown, malformed and other users'
ids all return 404 NOT_FOUND.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from app.api.deps import ActiveProfile, CurrentUser, RlsSession, parse_resource_id
from app.api.v1.schemas.budgets import (
    MONTH_PATTERN,
    BudgetResponse,
    BudgetUpsert,
    parse_month,
)
from app.services.budgets import BudgetService

router = APIRouter(prefix="/budgets", tags=["budgets"])

_AUTH_ERRORS: dict[int | str, dict[str, str]] = {
    401: {"description": "Missing or invalid bearer token (standard error envelope)"},
    403: {"description": "ACCOUNT_DELETION_IN_PROGRESS (standard error envelope)"},
    422: {"description": "VALIDATION_ERROR (standard error envelope)"},
}


@router.put(
    "/{category_id}/{month}",
    response_model=BudgetResponse,
    responses={
        **_AUTH_ERRORS,
        404: {"description": "NOT_FOUND: unknown or another user's category"},
        409: {"description": "CATEGORY_ARCHIVED (standard error envelope)"},
        422: {
            "description": "VALIDATION_ERROR or BUDGET_CATEGORY_MUST_BE_EXPENSE "
            "(standard error envelope)"
        },
    },
)
def set_budget(  # path params, body and the three dependencies
    category_id: str,
    month: str,
    body: BudgetUpsert,
    user: CurrentUser,
    session: RlsSession,
    _active: ActiveProfile,
) -> BudgetResponse:
    month_start = parse_month(month)
    summary = BudgetService(session).set_limit(
        user.user_id,
        category_id=parse_resource_id(category_id, "Category"),
        month_start=month_start,
        limit_inr=body.limit_inr,
    )
    return BudgetResponse.from_summary(summary)


@router.get("", response_model=list[BudgetResponse], responses=_AUTH_ERRORS)
def list_budgets(
    user: CurrentUser,
    session: RlsSession,
    _active: ActiveProfile,
    month: Annotated[str, Query(pattern=MONTH_PATTERN)],
) -> list[BudgetResponse]:
    summaries = BudgetService(session).list_for_month(user.user_id, parse_month(month))
    return [BudgetResponse.from_summary(s) for s in summaries]


@router.delete(
    "/{budget_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    responses={**_AUTH_ERRORS, 404: {"description": "NOT_FOUND (standard error envelope)"}},
)
def delete_budget(
    budget_id: str, user: CurrentUser, session: RlsSession, _active: ActiveProfile
) -> Response:
    BudgetService(session).delete(user.user_id, parse_resource_id(budget_id, "Budget"))
    return Response(status_code=status.HTTP_204_NO_CONTENT)
