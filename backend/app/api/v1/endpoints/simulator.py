"""Purchase Impact Simulator: Cash Now, Delayed Purchase, Hypothetical EMI (Milestone 8).

ADR-0003 (Safe-to-Spend, horizon cliff) and ADR-0010 (EMI horizon separation).
Every route depends on ``ActiveProfile`` (401 / 403 ACCOUNT_DELETION_IN_PROGRESS)
and runs in one RLS-bound transaction. Evaluating never writes: the stateless
``POST /simulator/evaluate`` and ``POST /simulator/scenarios/{id}/evaluate``
only read the caller's rows. Saved scenarios are created and archived, never
deleted. Unknown, malformed and other users' scenario ids all return 404
NOT_FOUND. A ``target_date`` outside ``d0 .. d0 + horizon_days`` is 422
TARGET_DATE_OUT_OF_RANGE.
"""

from __future__ import annotations

from fastapi import APIRouter, status
from fastapi.responses import JSONResponse

from app.api.deps import ActiveProfile, CurrentUser, RlsSession, parse_resource_id
from app.api.idempotency import Idempotency
from app.api.v1.schemas.simulator import (
    ScenarioCreate,
    ScenarioResponse,
    SimulationRequest,
    SimulationResponse,
)
from app.services.audit import AuditService
from app.services.simulator import SimulatorService

router = APIRouter(prefix="/simulator", tags=["simulator"])

_AUTH_ERRORS: dict[int | str, dict[str, str]] = {
    401: {"description": "Missing or invalid bearer token (standard error envelope)"},
    403: {"description": "ACCOUNT_DELETION_IN_PROGRESS (standard error envelope)"},
    422: {"description": "VALIDATION_ERROR (standard error envelope)"},
}
_TARGET_ERRORS: dict[int | str, dict[str, str]] = {
    422: {
        "description": ("VALIDATION_ERROR or TARGET_DATE_OUT_OF_RANGE (standard error envelope)")
    },
}
_NOT_FOUND: dict[int | str, dict[str, str]] = {
    404: {"description": "NOT_FOUND (standard error envelope)"},
}


@router.post(
    "/evaluate",
    response_model=SimulationResponse,
    responses={**_AUTH_ERRORS, **_TARGET_ERRORS},
)
def evaluate(
    body: SimulationRequest, user: CurrentUser, session: RlsSession, profile: ActiveProfile
) -> SimulationResponse:
    evaluation = SimulatorService(session).evaluate(user.user_id, profile, body.to_inputs())
    return SimulationResponse.from_evaluation(evaluation)


@router.get("/scenarios", response_model=list[ScenarioResponse], responses=_AUTH_ERRORS)
def list_scenarios(
    user: CurrentUser,
    session: RlsSession,
    _active: ActiveProfile,
    include_archived: bool = False,
) -> list[ScenarioResponse]:
    rows = SimulatorService(session).list_scenarios(user.user_id, include_archived=include_archived)
    return [ScenarioResponse.from_row(row) for row in rows]


@router.post(
    "/scenarios",
    status_code=status.HTTP_201_CREATED,
    response_model=ScenarioResponse,
    responses={**_AUTH_ERRORS, **_TARGET_ERRORS},
)
def create_scenario(
    body: ScenarioCreate, user: CurrentUser, session: RlsSession, idem: Idempotency
) -> ScenarioResponse | JSONResponse:
    def action() -> ScenarioResponse:
        row = SimulatorService(session).create(user.user_id, idem.profile, body.to_new())
        created = ScenarioResponse.from_row(row)
        AuditService(session).record(
            user.user_id,
            "purchase_scenario.created",
            created.id,
            {
                "purchase_amount_inr": created.purchase_amount_inr,
                "target_date": created.target_date,
                "horizon_days": created.horizon_days,
                "emi_mode": created.emi.mode if created.emi is not None else None,
            },
            idempotency_key=idem.key,
        )
        return created

    return idem.respond(body, status.HTTP_201_CREATED, action)


@router.get(
    "/scenarios/{scenario_id}",
    response_model=ScenarioResponse,
    responses={**_AUTH_ERRORS, **_NOT_FOUND},
)
def read_scenario(
    scenario_id: str, user: CurrentUser, session: RlsSession, _active: ActiveProfile
) -> ScenarioResponse:
    row = SimulatorService(session).get(
        user.user_id, parse_resource_id(scenario_id, "Purchase scenario")
    )
    return ScenarioResponse.from_row(row)


@router.post(
    "/scenarios/{scenario_id}/evaluate",
    response_model=SimulationResponse,
    responses={**_AUTH_ERRORS, **_TARGET_ERRORS, **_NOT_FOUND},
)
def evaluate_scenario(
    scenario_id: str, user: CurrentUser, session: RlsSession, profile: ActiveProfile
) -> SimulationResponse:
    evaluation = SimulatorService(session).evaluate_saved(
        user.user_id, profile, parse_resource_id(scenario_id, "Purchase scenario")
    )
    return SimulationResponse.from_evaluation(evaluation)


@router.post(
    "/scenarios/{scenario_id}/archive",
    response_model=ScenarioResponse,
    responses={**_AUTH_ERRORS, **_NOT_FOUND},
)
def archive_scenario(
    scenario_id: str, user: CurrentUser, session: RlsSession, _active: ActiveProfile
) -> ScenarioResponse:
    service = SimulatorService(session)
    scenario = parse_resource_id(scenario_id, "Purchase scenario")
    was_archived = service.get(user.user_id, scenario).is_archived
    archived = ScenarioResponse.from_row(service.archive(user.user_id, scenario))
    if not was_archived:  # archiving again changes nothing and records nothing
        AuditService(session).record(
            user.user_id,
            "purchase_scenario.archived",
            archived.id,
            {"is_archived_from": False, "is_archived_to": True},
        )
    return archived
