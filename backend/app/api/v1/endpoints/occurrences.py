"""Scheduled occurrences and settlement (Milestone 5; ADR-0004, ADR-0009).

Every route depends on ``ActiveProfile`` (401 / 403 ACCOUNT_DELETION_IN_PROGRESS)
and runs in one RLS-bound transaction. Unknown, malformed and other users'
ids all return 404 NOT_FOUND. ``is_overdue`` and the manual-settlement date
check use ``d0``, today in the caller's profile timezone.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, Query, status
from fastapi.responses import JSONResponse

from app.api.deps import ActiveProfile, CurrentUser, RlsSession, parse_resource_id
from app.api.idempotency import Idempotency
from app.api.v1.schemas.money import format_inr
from app.api.v1.schemas.recurring import (
    MatchCandidateResponse,
    OccurrenceCreate,
    OccurrenceResponse,
    OccurrenceStatus,
    OccurrenceType,
    ScoreBreakdown,
    SettleManual,
    SettleWithTransaction,
    SkipRequest,
)
from app.api.v1.schemas.transactions import TransactionResponse
from app.core.errors import AppError
from app.repositories.scheduled_occurrences import OccurrenceFilters
from app.services.audit import AuditService
from app.services.clock import local_today
from app.services.occurrences import ManualSettlement, NewOccurrence, OccurrenceService

router = APIRouter(prefix="/occurrences", tags=["occurrences"])

_AUTH_ERRORS: dict[int | str, dict[str, str]] = {
    401: {"description": "Missing or invalid bearer token (standard error envelope)"},
    403: {"description": "ACCOUNT_DELETION_IN_PROGRESS (standard error envelope)"},
    422: {"description": "VALIDATION_ERROR (standard error envelope)"},
}
_NOT_FOUND: dict[int | str, dict[str, str]] = {
    404: {"description": "NOT_FOUND: unknown occurrence or another user's"}
}
_NOT_PENDING: dict[int | str, dict[str, str]] = {
    409: {"description": "OCCURRENCE_NOT_PENDING (standard error envelope)"}
}

MAX_PAGE_SIZE = 200


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=OccurrenceResponse,
    responses={
        **_AUTH_ERRORS,
        404: {"description": "NOT_FOUND: account or category (standard error envelope)"},
        409: {"description": "ACCOUNT_ARCHIVED or CATEGORY_ARCHIVED (standard error envelope)"},
        422: {
            "description": "VALIDATION_ERROR or CATEGORY_KIND_MISMATCH (standard error envelope)"
        },
    },
)
def create_occurrence(
    body: OccurrenceCreate, user: CurrentUser, session: RlsSession, profile: ActiveProfile
) -> OccurrenceResponse:
    occurrence = OccurrenceService(session).create(
        user.user_id,
        NewOccurrence(
            account_id=body.account_id,
            title=body.title,
            occurrence_type=body.occurrence_type,
            expected_date=body.expected_date,
            expected_amount_inr=body.expected_amount_inr,
            category_id=body.category_id,
            certainty=body.certainty,
        ),
    )
    return OccurrenceResponse.build(occurrence, today=local_today(profile.timezone))


@router.get("", response_model=list[OccurrenceResponse], responses=_AUTH_ERRORS)
def list_occurrences(  # noqa: PLR0913, PLR0917  # one parameter per documented filter
    user: CurrentUser,
    session: RlsSession,
    profile: ActiveProfile,
    from_date: date | None = None,
    to_date: date | None = None,
    status: OccurrenceStatus | None = None,
    occurrence_type: OccurrenceType | None = None,
    account_id: UUID | None = None,
    rule_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 50,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> list[OccurrenceResponse]:
    if from_date is not None and to_date is not None and from_date > to_date:
        raise AppError(
            status_code=422, code="VALIDATION_ERROR", message="from_date must not be after to_date."
        )
    filters = OccurrenceFilters(
        from_date=from_date,
        to_date=to_date,
        status=status,
        occurrence_type=occurrence_type,
        account_id=account_id,
        rule_id=rule_id,
    )
    occurrences = OccurrenceService(session).list_for_user(
        user.user_id, filters, limit=limit, offset=offset
    )
    today = local_today(profile.timezone)
    return [OccurrenceResponse.build(o, today=today) for o in occurrences]


@router.get(
    "/{occurrence_id}",
    response_model=OccurrenceResponse,
    responses={**_AUTH_ERRORS, **_NOT_FOUND},
)
def read_occurrence(
    occurrence_id: str, user: CurrentUser, session: RlsSession, profile: ActiveProfile
) -> OccurrenceResponse:
    occurrence = OccurrenceService(session).get(
        user.user_id, parse_resource_id(occurrence_id, "Occurrence")
    )
    return OccurrenceResponse.build(occurrence, today=local_today(profile.timezone))


@router.get(
    "/{occurrence_id}/match-candidates",
    response_model=list[MatchCandidateResponse],
    responses={**_AUTH_ERRORS, **_NOT_FOUND, **_NOT_PENDING},
)
def match_candidates(
    occurrence_id: str, user: CurrentUser, session: RlsSession, _active: ActiveProfile
) -> list[MatchCandidateResponse]:
    candidates = OccurrenceService(session).match_candidates(
        user.user_id, parse_resource_id(occurrence_id, "Occurrence")
    )
    responses: list[MatchCandidateResponse] = []
    for candidate in candidates:
        match = candidate.match
        if match.band is None:  # pragma: no cover - rank_candidates drops these
            continue
        responses.append(
            MatchCandidateResponse(
                transaction=TransactionResponse.model_validate(candidate.transaction),
                score=match.score,
                band=match.band,  # type: ignore[arg-type]  # HIGH/MEDIUM/LOW
                breakdown=ScoreBreakdown(
                    amount=match.amount_points,
                    date=match.date_points,
                    account=match.account_points,
                    category_title=match.category_title_points,
                ),
                date_distance_days=match.date_distance_days,
                amount_difference_inr=format_inr(match.amount_difference_inr),
            )
        )
    return responses


@router.post(
    "/{occurrence_id}/settle-with-transaction",
    response_model=OccurrenceResponse,
    responses={
        **_AUTH_ERRORS,
        404: {"description": "NOT_FOUND: occurrence or transaction (standard error envelope)"},
        409: {
            "description": "OCCURRENCE_NOT_PENDING, TRANSACTION_VOIDED or "
            "TRANSACTION_ALREADY_MATCHED (standard error envelope)"
        },
        422: {
            "description": "VALIDATION_ERROR or TRANSACTION_TYPE_MISMATCH (standard error envelope)"
        },
    },
)
def settle_with_transaction(
    occurrence_id: str,
    body: SettleWithTransaction,
    user: CurrentUser,
    session: RlsSession,
    idem: Idempotency,
) -> OccurrenceResponse | JSONResponse:
    def action() -> OccurrenceResponse:
        occurrence = OccurrenceService(session).settle_with_transaction(
            user.user_id, parse_resource_id(occurrence_id, "Occurrence"), body.transaction_id
        )
        settled = OccurrenceResponse.build(occurrence, today=local_today(idem.profile.timezone))
        AuditService(session).record(
            user.user_id,
            "occurrence.settled_with_txn",
            settled.id,
            {
                "account_id": settled.account_id,
                "transaction_id": settled.matched_transaction_id,
                "expected_amount_inr": settled.expected_amount_inr,
                "status_from": "PENDING",
                "status_to": settled.status,
            },
            idempotency_key=idem.key,
        )
        return settled

    return idem.respond(body, status.HTTP_200_OK, action)


@router.post(
    "/{occurrence_id}/settle-manual",
    response_model=OccurrenceResponse,
    responses={
        **_AUTH_ERRORS,
        **_NOT_FOUND,
        **_NOT_PENDING,
        422: {
            "description": "VALIDATION_ERROR or SETTLEMENT_DATE_IN_FUTURE (standard error envelope)"
        },
    },
)
def settle_manual(
    occurrence_id: str,
    body: SettleManual,
    user: CurrentUser,
    session: RlsSession,
    idem: Idempotency,
) -> OccurrenceResponse | JSONResponse:
    def action() -> OccurrenceResponse:
        timezone = idem.profile.timezone
        today = local_today(timezone)
        occurrence = OccurrenceService(session).settle_manual(
            user.user_id,
            parse_resource_id(occurrence_id, "Occurrence"),
            ManualSettlement(
                settled_date=body.settled_date,
                settled_amount_inr=body.settled_amount_inr,
                settlement_note=body.settlement_note,
            ),
            timezone=timezone,
            today=today,
        )
        settled = OccurrenceResponse.build(occurrence, today=today)
        AuditService(session).record(
            user.user_id,
            "occurrence.settled_manual",
            settled.id,
            {
                "account_id": settled.account_id,
                "expected_amount_inr": settled.expected_amount_inr,
                "settled_amount_inr": settled.settled_amount_inr,
                "settled_date": settled.settled_date,
                "status_from": "PENDING",
                "status_to": settled.status,
            },
            idempotency_key=idem.key,
        )
        return settled

    return idem.respond(body, status.HTTP_200_OK, action)


@router.post(
    "/{occurrence_id}/skip",
    response_model=OccurrenceResponse,
    responses={**_AUTH_ERRORS, **_NOT_FOUND, **_NOT_PENDING},
)
def skip_occurrence(
    occurrence_id: str,
    user: CurrentUser,
    session: RlsSession,
    profile: ActiveProfile,
    body: Annotated[SkipRequest | None, Body()] = None,
) -> OccurrenceResponse:
    occurrence = OccurrenceService(session).skip(
        user.user_id,
        parse_resource_id(occurrence_id, "Occurrence"),
        note=body.settlement_note if body is not None else None,
    )
    skipped = OccurrenceResponse.build(occurrence, today=local_today(profile.timezone))
    AuditService(session).record(
        user.user_id,
        "occurrence.skipped",
        skipped.id,
        {
            "account_id": skipped.account_id,
            "expected_amount_inr": skipped.expected_amount_inr,
            "status_from": "PENDING",
            "status_to": skipped.status,
        },
    )
    return skipped
