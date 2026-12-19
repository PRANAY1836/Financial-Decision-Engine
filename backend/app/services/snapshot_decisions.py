"""Snapshot transaction decisions (ADR-0001).

For one balance snapshot, the user records whether a transaction on the *same*
account is already reflected in that snapshot's balance
(``INCLUDED_IN_SNAPSHOT``) or not (``EXCLUDED_FROM_SNAPSHOT``). There is one
decision per (snapshot, transaction); recording again replaces it.

The account, the snapshot and the transaction must all belong to the caller,
and the snapshot and the transaction must both belong to ``account_id``;
anything else is 404. The account-aware composite foreign keys enforce the same
rule in PostgreSQL.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.orm import Session

from app.models.snapshot_transaction_decision import SnapshotTransactionDecision
from app.repositories.accounts import AccountRepository
from app.repositories.balance_snapshots import BalanceSnapshotRepository
from app.repositories.snapshot_decisions import DecisionKey, SnapshotDecisionRepository
from app.repositories.transactions import TransactionRepository
from app.services.errors import not_found


class SnapshotDecisionService:
    def __init__(self, session: Session) -> None:
        self._accounts = AccountRepository(session)
        self._snapshots = BalanceSnapshotRepository(session)
        self._transactions = TransactionRepository(session)
        self._decisions = SnapshotDecisionRepository(session)

    def record(
        self, user_id: UUID, key: DecisionKey, *, decision: str, reason: str | None
    ) -> SnapshotTransactionDecision:
        self._require_snapshot(user_id, key.account_id, key.snapshot_id)
        if self._transactions.get_on_account(user_id, key.account_id, key.transaction_id) is None:
            raise not_found("Transaction")
        return self._decisions.upsert(user_id, key, decision=decision, reason=reason)

    def list_for_snapshot(
        self, user_id: UUID, *, account_id: UUID, snapshot_id: UUID
    ) -> list[SnapshotTransactionDecision]:
        self._require_snapshot(user_id, account_id, snapshot_id)
        return self._decisions.list_for_snapshot(user_id, account_id, snapshot_id)

    def _require_snapshot(self, user_id: UUID, account_id: UUID, snapshot_id: UUID) -> None:
        if self._accounts.get(user_id, account_id) is None:
            raise not_found("Account")
        if self._snapshots.get_on_account(user_id, account_id, snapshot_id) is None:
            raise not_found("Snapshot")
