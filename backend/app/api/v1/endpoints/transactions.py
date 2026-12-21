"""Expenses, income and refunds (Milestone 4).

Every route depends on ``ActiveProfile`` (401 / 403 ACCOUNT_DELETION_IN_PROGRESS)
and runs in one RLS-bound transaction. Unknown, malformed and other users'
ids all return 404 NOT_FOUND. Transfer legs are listed here but created,
edited and voided only through ``/transfers``.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, Query, status
from fastapi.responses import JSONResponse

from app.api.deps import ActiveProfile, CurrentUser, RlsSession, parse_resource_id
from app.api.idempotency import Idempotency
from app.api.v1.schemas.transactions import (
    TransactionCreate,
    TransactionResponse,
    TransactionUpdate,
    TxnStatus,
    TxnType,
    VoidRequest,
)
from app.core.errors import AppError
from app.repositories.transactions import TransactionFilters
from app.services.audit import AuditService
from app.services.transactions import NewTransaction, TransactionService

router = APIRouter(prefix="/transactions", tags=["transactions"])

_AUTH_ERRORS: dict[int | str, dict[str, str]] = {
    401: {"description": "Missing or invalid bearer token (standard error envelope)"},
    403: {"description": "ACCOUNT_DELETION_IN_PROGRESS (standard error envelope)"},
    422: {"description": "VALIDATION_ERROR (standard error envelope)"},
}
_NOT_FOUND: dict[int | str, dict[str, str]] = {
    404: {
        "description": "NOT_FOUND: unknown transaction or another user's (standard error envelope)"
    }
}

MAX_PAGE_SIZE = 200


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=TransactionResponse,
    responses={
        **_AUTH_ERRORS,
        404: {"description": "NOT_FOUND: account or category (standard error envelope)"},
        409: {"description": "ACCOUNT_ARCHIVED or CATEGORY_ARCHIVED (standard error envelope)"},
        422: {
            "description": "VALIDATION_ERROR or CATEGORY_KIND_MISMATCH (standard error envelope)"
        },
    },
)
def create_transaction(
    body: TransactionCreate, user: CurrentUser, session: RlsSession, idem: Idempotency
) -> TransactionResponse | JSONResponse:
    def action() -> TransactionResponse:
        transaction = TransactionService(session).create(
            user.user_id,
            NewTransaction(
                account_id=body.account_id,
                txn_type=body.txn_type,
                amount_inr=body.amount_inr,
                txn_date=body.txn_date,
                merchant_or_title=body.merchant_or_title,
                category_id=body.category_id,
                txn_time_at=body.txn_time_at,
                note=body.note,
                status=body.status,
            ),
        )
        created = TransactionResponse.model_validate(transaction)
        AuditService(session).record(
            user.user_id,
            "transaction.created",
            created.id,
            {
                "account_id": created.account_id,
                "category_id": created.category_id,
                "txn_type": created.txn_type,
                "status": created.status,
                "amount_inr": created.amount_inr,
                "txn_date": created.txn_date,
            },
            idempotency_key=idem.key,
        )
        return created

    return idem.respond(body, status.HTTP_201_CREATED, action)


@router.get("", response_model=list[TransactionResponse], responses=_AUTH_ERRORS)
def list_transactions(  # noqa: PLR0913, PLR0917  # one parameter per documented filter
    user: CurrentUser,
    session: RlsSession,
    _active: ActiveProfile,
    account_id: UUID | None = None,
    category_id: UUID | None = None,
    txn_type: TxnType | None = None,
    status: TxnStatus | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    include_voided: bool = False,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 50,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> list[TransactionResponse]:
    if from_date is not None and to_date is not None and from_date > to_date:
        raise AppError(
            status_code=422, code="VALIDATION_ERROR", message="from_date must not be after to_date."
        )
    filters = TransactionFilters(
        account_id=account_id,
        category_id=category_id,
        txn_type=txn_type,
        status=status,
        from_date=from_date,
        to_date=to_date,
        include_voided=include_voided,
    )
    transactions = TransactionService(session).list_for_user(
        user.user_id, filters, limit=limit, offset=offset
    )
    return [TransactionResponse.model_validate(t) for t in transactions]


@router.get(
    "/{transaction_id}",
    response_model=TransactionResponse,
    responses={**_AUTH_ERRORS, **_NOT_FOUND},
)
def read_transaction(
    transaction_id: str, user: CurrentUser, session: RlsSession, _active: ActiveProfile
) -> TransactionResponse:
    transaction = TransactionService(session).get(
        user.user_id, parse_resource_id(transaction_id, "Transaction")
    )
    return TransactionResponse.model_validate(transaction)


@router.patch(
    "/{transaction_id}",
    response_model=TransactionResponse,
    responses={
        **_AUTH_ERRORS,
        404: {"description": "NOT_FOUND: transaction or category (standard error envelope)"},
        409: {
            "description": "TRANSFER_MANAGED_SEPARATELY, TRANSACTION_VOIDED or "
            "CATEGORY_ARCHIVED (standard error envelope)"
        },
        422: {
            "description": "VALIDATION_ERROR or CATEGORY_KIND_MISMATCH (standard error envelope)"
        },
    },
)
def update_transaction(
    transaction_id: str,
    body: TransactionUpdate,
    user: CurrentUser,
    session: RlsSession,
    _active: ActiveProfile,
) -> TransactionResponse:
    transaction = TransactionService(session).update(
        user.user_id, parse_resource_id(transaction_id, "Transaction"), body.changes()
    )
    return TransactionResponse.model_validate(transaction)


@router.post(
    "/{transaction_id}/void",
    response_model=TransactionResponse,
    responses={
        **_AUTH_ERRORS,
        **_NOT_FOUND,
        409: {
            "description": "TRANSFER_MANAGED_SEPARATELY or TRANSACTION_ALREADY_VOIDED "
            "(standard error envelope)"
        },
    },
)
def void_transaction(
    transaction_id: str,
    user: CurrentUser,
    session: RlsSession,
    idem: Idempotency,
    body: Annotated[VoidRequest | None, Body()] = None,
) -> TransactionResponse | JSONResponse:
    def action() -> TransactionResponse:
        transaction = TransactionService(session).void(
            user.user_id,
            parse_resource_id(transaction_id, "Transaction"),
            void_reason=body.void_reason if body is not None else None,
        )
        voided = TransactionResponse.model_validate(transaction)
        AuditService(session).record(
            user.user_id,
            "transaction.voided",
            voided.id,
            {
                "account_id": voided.account_id,
                "txn_type": voided.txn_type,
                "amount_inr": voided.amount_inr,
                "txn_date": voided.txn_date,
                "status_to": voided.status,
            },
            idempotency_key=idem.key,
        )
        return voided

    return idem.respond(body, status.HTTP_200_OK, action)
