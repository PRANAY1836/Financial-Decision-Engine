"""Account-to-account transfers (Milestone 4, ADR-0006).

Creating or voiding a transfer writes the header and both legs in the
request's single transaction; the deferred validator re-checks them at COMMIT.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, Query, status
from fastapi.responses import JSONResponse

from app.api.deps import ActiveProfile, CurrentUser, RlsSession, parse_resource_id
from app.api.idempotency import Idempotency
from app.api.v1.schemas.transactions import VoidRequest
from app.api.v1.schemas.transfers import TransferCreate, TransferResponse
from app.services.audit import AuditService, MetadataValue
from app.services.transfers import NewTransfer, TransferService

router = APIRouter(prefix="/transfers", tags=["transfers"])

_AUTH_ERRORS: dict[int | str, dict[str, str]] = {
    401: {"description": "Missing or invalid bearer token (standard error envelope)"},
    403: {"description": "ACCOUNT_DELETION_IN_PROGRESS (standard error envelope)"},
    422: {"description": "VALIDATION_ERROR (standard error envelope)"},
}
_INTEGRITY: dict[int | str, dict[str, str]] = {
    500: {
        "description": "TRANSFER_INTEGRITY_VIOLATION: the deferred validator rejected the "
        "commit and nothing was saved (standard error envelope)"
    }
}

MAX_PAGE_SIZE = 200


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=TransferResponse,
    responses={
        **_AUTH_ERRORS,
        **_INTEGRITY,
        404: {"description": "NOT_FOUND: either account (standard error envelope)"},
        409: {"description": "ACCOUNT_ARCHIVED (standard error envelope)"},
    },
)
def create_transfer(
    body: TransferCreate, user: CurrentUser, session: RlsSession, idem: Idempotency
) -> TransferResponse | JSONResponse:
    def action() -> TransferResponse:
        view = TransferService(session).create(
            user.user_id,
            NewTransfer(
                from_account_id=body.from_account_id,
                to_account_id=body.to_account_id,
                amount_inr=body.amount_inr,
                transfer_date=body.transfer_date,
                transfer_time_at=body.transfer_time_at,
                note=body.note,
            ),
        )
        created = TransferResponse.from_view(view)
        _audit_transfer(session, user.user_id, "transfer.created", created, idem.key)
        return created

    return idem.respond(body, status.HTTP_201_CREATED, action)


def _audit_transfer(
    session: RlsSession,
    user_id: UUID,
    event_type: str,
    transfer: TransferResponse,
    idempotency_key: str | None,
) -> None:
    metadata: dict[str, MetadataValue] = {
        "from_account_id": transfer.from_account_id,
        "to_account_id": transfer.to_account_id,
        "amount_inr": transfer.amount_inr,
        "transfer_date": transfer.transfer_date,
    }
    if event_type == "transfer.voided":
        metadata["status_to"] = transfer.status
    AuditService(session).record(
        user_id, event_type, transfer.id, metadata, idempotency_key=idempotency_key
    )


@router.get("", response_model=list[TransferResponse], responses=_AUTH_ERRORS)
def list_transfers(
    user: CurrentUser,
    session: RlsSession,
    _active: ActiveProfile,
    include_voided: bool = False,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 50,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> list[TransferResponse]:
    views = TransferService(session).list_for_user(
        user.user_id, include_voided=include_voided, limit=limit, offset=offset
    )
    return [TransferResponse.from_view(view) for view in views]


@router.post(
    "/{transfer_id}/void",
    response_model=TransferResponse,
    responses={
        **_AUTH_ERRORS,
        **_INTEGRITY,
        404: {
            "description": "NOT_FOUND: unknown transfer or another user's (standard error envelope)"
        },
        409: {"description": "TRANSFER_ALREADY_VOIDED (standard error envelope)"},
    },
)
def void_transfer(
    transfer_id: str,
    user: CurrentUser,
    session: RlsSession,
    idem: Idempotency,
    body: Annotated[VoidRequest | None, Body()] = None,
) -> TransferResponse | JSONResponse:
    def action() -> TransferResponse:
        view = TransferService(session).void(
            user.user_id,
            parse_resource_id(transfer_id, "Transfer"),
            void_reason=body.void_reason if body is not None else None,
        )
        voided = TransferResponse.from_view(view)
        _audit_transfer(session, user.user_id, "transfer.voided", voided, idem.key)
        return voided

    return idem.respond(body, status.HTTP_200_OK, action)
