"""Savings goals and planned EARMARK allocations (Milestone 6; ADR-0006).

Every route depends on ``ActiveProfile`` (401 / 403 ACCOUNT_DELETION_IN_PROGRESS)
and runs in one RLS-bound transaction. Unknown, malformed and other users'
ids all return 404 NOT_FOUND.
"""

from __future__ import annotations

from fastapi import APIRouter, status

from app.api.deps import ActiveProfile, CurrentUser, RlsSession, parse_resource_id
from app.api.v1.schemas.savings import (
    AllocationCreate,
    AllocationResponse,
    AllocationUpdate,
    SavingsGoalCreate,
    SavingsGoalResponse,
    SavingsGoalUpdate,
)
from app.services.savings import NewAllocation, NewGoal, SavingsService

router = APIRouter(prefix="/savings-goals", tags=["savings"])
allocations_router = APIRouter(prefix="/savings-allocations", tags=["savings"])

_AUTH_ERRORS: dict[int | str, dict[str, str]] = {
    401: {"description": "Missing or invalid bearer token (standard error envelope)"},
    403: {"description": "ACCOUNT_DELETION_IN_PROGRESS (standard error envelope)"},
    422: {"description": "VALIDATION_ERROR (standard error envelope)"},
}
_NOT_FOUND: dict[int | str, dict[str, str]] = {
    404: {"description": "NOT_FOUND (standard error envelope)"},
}
_GOAL_WRITE_ERRORS: dict[int | str, dict[str, str]] = {
    404: {"description": "NOT_FOUND: goal or dedicated account (standard error envelope)"},
    409: {"description": "GOAL_NAME_CONFLICT or ACCOUNT_ARCHIVED (standard error envelope)"},
}
_ALLOCATION_WRITE_ERRORS: dict[int | str, dict[str, str]] = {
    404: {"description": "NOT_FOUND: goal, allocation or account (standard error envelope)"},
    409: {"description": "GOAL_ARCHIVED or ACCOUNT_ARCHIVED (standard error envelope)"},
}


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=SavingsGoalResponse,
    responses={**_AUTH_ERRORS, **_GOAL_WRITE_ERRORS},
)
def create_goal(
    body: SavingsGoalCreate, user: CurrentUser, session: RlsSession, _active: ActiveProfile
) -> SavingsGoalResponse:
    summary = SavingsService(session).create_goal(
        user.user_id,
        NewGoal(
            name=body.name,
            target_amount_inr=body.target_amount_inr,
            target_date=body.target_date,
            dedicated_account_id=body.dedicated_account_id,
            note=body.note,
        ),
    )
    return SavingsGoalResponse.from_summary(summary)


@router.get("", response_model=list[SavingsGoalResponse], responses=_AUTH_ERRORS)
def list_goals(
    user: CurrentUser,
    session: RlsSession,
    _active: ActiveProfile,
    include_archived: bool = False,
) -> list[SavingsGoalResponse]:
    summaries = SavingsService(session).list_goals(user.user_id, include_archived=include_archived)
    return [SavingsGoalResponse.from_summary(s) for s in summaries]


@router.get(
    "/{goal_id}",
    response_model=SavingsGoalResponse,
    responses={**_AUTH_ERRORS, **_NOT_FOUND},
)
def read_goal(
    goal_id: str, user: CurrentUser, session: RlsSession, _active: ActiveProfile
) -> SavingsGoalResponse:
    summary = SavingsService(session).get_goal(
        user.user_id, parse_resource_id(goal_id, "Savings goal")
    )
    return SavingsGoalResponse.from_summary(summary)


@router.patch(
    "/{goal_id}",
    response_model=SavingsGoalResponse,
    responses={**_AUTH_ERRORS, **_GOAL_WRITE_ERRORS},
)
def update_goal(
    goal_id: str,
    body: SavingsGoalUpdate,
    user: CurrentUser,
    session: RlsSession,
    _active: ActiveProfile,
) -> SavingsGoalResponse:
    summary = SavingsService(session).update_goal(
        user.user_id, parse_resource_id(goal_id, "Savings goal"), body.changes()
    )
    return SavingsGoalResponse.from_summary(summary)


@router.post(
    "/{goal_id}/allocations",
    status_code=status.HTTP_201_CREATED,
    response_model=AllocationResponse,
    responses={**_AUTH_ERRORS, **_ALLOCATION_WRITE_ERRORS},
)
def add_allocation(
    goal_id: str,
    body: AllocationCreate,
    user: CurrentUser,
    session: RlsSession,
    _active: ActiveProfile,
) -> AllocationResponse:
    allocation = SavingsService(session).add_allocation(
        user.user_id,
        parse_resource_id(goal_id, "Savings goal"),
        NewAllocation(
            allocation_date=body.allocation_date,
            amount_inr=body.amount_inr,
            source_account_id=body.source_account_id,
            note=body.note,
        ),
    )
    return AllocationResponse.model_validate(allocation)


@router.get(
    "/{goal_id}/allocations",
    response_model=list[AllocationResponse],
    responses={**_AUTH_ERRORS, **_NOT_FOUND},
)
def list_allocations(
    goal_id: str, user: CurrentUser, session: RlsSession, _active: ActiveProfile
) -> list[AllocationResponse]:
    allocations = SavingsService(session).list_allocations(
        user.user_id, parse_resource_id(goal_id, "Savings goal")
    )
    return [AllocationResponse.model_validate(a) for a in allocations]


@allocations_router.patch(
    "/{allocation_id}",
    response_model=AllocationResponse,
    responses={**_AUTH_ERRORS, **_ALLOCATION_WRITE_ERRORS},
)
def update_allocation(
    allocation_id: str,
    body: AllocationUpdate,
    user: CurrentUser,
    session: RlsSession,
    _active: ActiveProfile,
) -> AllocationResponse:
    allocation = SavingsService(session).update_allocation(
        user.user_id, parse_resource_id(allocation_id, "Savings allocation"), body.changes()
    )
    return AllocationResponse.model_validate(allocation)
