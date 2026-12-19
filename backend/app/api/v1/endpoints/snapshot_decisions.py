"""Snapshot transaction decisions (Milestone 4, ADR-0001).

``/accounts/{account_id}/snapshots/{snapshot_id}/decisions``: the account, the
snapshot and the transaction must all be the caller's, and the snapshot and
transaction must belong to that account; otherwise 404 NOT_FOUND.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.deps import ActiveProfile, CurrentUser, RlsSession, parse_resource_id
from app.api.v1.schemas.snapshot_decisions import DecisionResponse, DecisionUpsert
from app.repositories.snapshot_decisions import DecisionKey
from app.services.snapshot_decisions import SnapshotDecisionService

router = APIRouter(prefix="/accounts", tags=["snapshot decisions"])

_ERRORS: dict[int | str, dict[str, str]] = {
    401: {"description": "Missing or invalid bearer token (standard error envelope)"},
    403: {"description": "ACCOUNT_DELETION_IN_PROGRESS (standard error envelope)"},
    404: {
        "description": "NOT_FOUND: account, snapshot or transaction unknown, another user's, "
        "or not on this account (standard error envelope)"
    },
    422: {"description": "VALIDATION_ERROR (standard error envelope)"},
}


@router.put(
    "/{account_id}/snapshots/{snapshot_id}/decisions/{transaction_id}",
    response_model=DecisionResponse,
    responses=_ERRORS,
)
def record_decision(  # noqa: PLR0913, PLR0917  # three path ids, body and dependencies
    account_id: str,
    snapshot_id: str,
    transaction_id: str,
    body: DecisionUpsert,
    user: CurrentUser,
    session: RlsSession,
    _active: ActiveProfile,
) -> DecisionResponse:
    decision = SnapshotDecisionService(session).record(
        user.user_id,
        DecisionKey(
            account_id=parse_resource_id(account_id, "Account"),
            snapshot_id=parse_resource_id(snapshot_id, "Snapshot"),
            transaction_id=parse_resource_id(transaction_id, "Transaction"),
        ),
        decision=body.decision,
        reason=body.reason,
    )
    return DecisionResponse.model_validate(decision)


@router.get(
    "/{account_id}/snapshots/{snapshot_id}/decisions",
    response_model=list[DecisionResponse],
    responses=_ERRORS,
)
def list_decisions(
    account_id: str,
    snapshot_id: str,
    user: CurrentUser,
    session: RlsSession,
    _active: ActiveProfile,
) -> list[DecisionResponse]:
    decisions = SnapshotDecisionService(session).list_for_snapshot(
        user.user_id,
        account_id=parse_resource_id(account_id, "Account"),
        snapshot_id=parse_resource_id(snapshot_id, "Snapshot"),
    )
    return [DecisionResponse.model_validate(d) for d in decisions]
