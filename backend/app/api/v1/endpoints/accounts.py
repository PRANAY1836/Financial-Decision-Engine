"""Accounts and their balance snapshots (Milestone 3).

Every route depends on ``ActiveProfile`` (401 / 403 ACCOUNT_DELETION_IN_PROGRESS)
and runs in one RLS-bound transaction. Unknown, malformed and other users'
ids all return 404 NOT_FOUND.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, status
from fastapi.responses import JSONResponse

from app.api.deps import ActiveProfile, CurrentUser, RlsSession, parse_resource_id
from app.api.idempotency import Idempotency
from app.api.v1.schemas.accounts import AccountCreate, AccountResponse, AccountUpdate
from app.api.v1.schemas.snapshots import SnapshotCreate, SnapshotResponse
from app.services.accounts import AccountService
from app.services.audit import AuditService
from app.services.snapshots import NewSnapshot, SnapshotService

router = APIRouter(prefix="/accounts", tags=["accounts"])

_AUTH_ERRORS: dict[int | str, dict[str, str]] = {
    401: {"description": "Missing or invalid bearer token (standard error envelope)"},
    403: {"description": "ACCOUNT_DELETION_IN_PROGRESS (standard error envelope)"},
    422: {"description": "VALIDATION_ERROR (standard error envelope)"},
}
_NOT_FOUND: dict[int | str, dict[str, str]] = {
    404: {"description": "NOT_FOUND: unknown account or another user's (standard error envelope)"}
}
_NAME_CONFLICT: dict[int | str, dict[str, str]] = {
    409: {"description": "ACCOUNT_NAME_CONFLICT (standard error envelope)"}
}

MAX_SNAPSHOTS_PER_PAGE = 500


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=AccountResponse,
    responses={**_AUTH_ERRORS, **_NAME_CONFLICT},
)
def create_account(
    body: AccountCreate, user: CurrentUser, session: RlsSession, _active: ActiveProfile
) -> AccountResponse:
    view = AccountService(session).create(
        user.user_id, name=body.name, account_type=body.account_type
    )
    return AccountResponse.from_view(view)


@router.get("", response_model=list[AccountResponse], responses=_AUTH_ERRORS)
def list_accounts(
    user: CurrentUser,
    session: RlsSession,
    _active: ActiveProfile,
    include_archived: bool = False,
) -> list[AccountResponse]:
    views = AccountService(session).list_for_user(user.user_id, include_archived=include_archived)
    return [AccountResponse.from_view(view) for view in views]


@router.get(
    "/{account_id}", response_model=AccountResponse, responses={**_AUTH_ERRORS, **_NOT_FOUND}
)
def read_account(
    account_id: str, user: CurrentUser, session: RlsSession, _active: ActiveProfile
) -> AccountResponse:
    view = AccountService(session).get(user.user_id, parse_resource_id(account_id, "Account"))
    return AccountResponse.from_view(view)


@router.patch(
    "/{account_id}",
    response_model=AccountResponse,
    responses={**_AUTH_ERRORS, **_NOT_FOUND, **_NAME_CONFLICT},
)
def update_account(
    account_id: str,
    body: AccountUpdate,
    user: CurrentUser,
    session: RlsSession,
    _active: ActiveProfile,
) -> AccountResponse:
    view = AccountService(session).update(
        user.user_id, parse_resource_id(account_id, "Account"), body.changes()
    )
    return AccountResponse.from_view(view)


@router.post(
    "/{account_id}/snapshots",
    status_code=status.HTTP_201_CREATED,
    response_model=SnapshotResponse,
    responses={
        **_AUTH_ERRORS,
        **_NOT_FOUND,
        409: {"description": "ACCOUNT_ARCHIVED (standard error envelope)"},
        422: {
            "description": "VALIDATION_ERROR, SNAPSHOT_BOUNDARY_IN_FUTURE or "
            "SNAPSHOT_DATE_MISMATCH (standard error envelope)"
        },
    },
)
def record_snapshot(
    account_id: str,
    body: SnapshotCreate,
    user: CurrentUser,
    session: RlsSession,
    idem: Idempotency,
) -> SnapshotResponse | JSONResponse:
    def action() -> SnapshotResponse:
        snapshot = SnapshotService(session).record(
            user.user_id,
            parse_resource_id(account_id, "Account"),
            NewSnapshot(
                balance_inr=body.balance_inr,
                balance_basis=body.balance_basis,
                boundary_mode=body.boundary_mode,
                snapshot_date=body.snapshot_date,
                snapshot_time_at=body.snapshot_time_at,
                snapshot_timezone=body.snapshot_timezone,
                note=body.note,
            ),
            default_timezone=idem.profile.timezone,
        )
        created = SnapshotResponse.model_validate(snapshot)
        AuditService(session).record(
            user.user_id,
            "snapshot.created",
            created.id,
            {
                "account_id": created.account_id,
                "balance_inr": created.balance_inr,
                "boundary_mode": created.boundary_mode,
                "snapshot_date": created.snapshot_date,
            },
            idempotency_key=idem.key,
        )
        return created

    return idem.respond(body, status.HTTP_201_CREATED, action)


@router.get(
    "/{account_id}/snapshots",
    response_model=list[SnapshotResponse],
    responses={**_AUTH_ERRORS, **_NOT_FOUND},
)
def list_snapshots(
    account_id: str,
    user: CurrentUser,
    session: RlsSession,
    _active: ActiveProfile,
    limit: Annotated[int, Query(ge=1, le=MAX_SNAPSHOTS_PER_PAGE)] = 100,
) -> list[SnapshotResponse]:
    snapshots = SnapshotService(session).list_for_account(
        user.user_id, parse_resource_id(account_id, "Account"), limit=limit
    )
    return [SnapshotResponse.model_validate(s) for s in snapshots]
