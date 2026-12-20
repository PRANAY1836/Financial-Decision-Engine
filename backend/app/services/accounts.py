"""Account use cases: create, list with freshness, update/archive."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.db.errors import is_unique_violation
from app.domain.snapshot_rules import Freshness, classify_freshness
from app.models.account import Account
from app.models.balance_snapshot import BalanceSnapshot
from app.repositories.accounts import AccountRepository
from app.repositories.balance_snapshots import BalanceSnapshotRepository
from app.services.errors import not_found
from app.services.snapshots import utcnow

ACCOUNT_NAME_INDEX = "ux_accounts_user_id_active_name"
UPDATABLE_FIELDS = frozenset({"name", "account_type", "is_archived"})


def account_name_conflict() -> AppError:
    return AppError(
        status_code=409,
        code="ACCOUNT_NAME_CONFLICT",
        message="An active account with this name already exists.",
    )


@dataclass(frozen=True, slots=True)
class AccountView:
    account: Account
    latest_snapshot: BalanceSnapshot | None
    freshness: Freshness


class AccountService:
    def __init__(self, session: Session) -> None:
        self._session = session
        self._accounts = AccountRepository(session)
        self._snapshots = BalanceSnapshotRepository(session)

    def create(self, user_id: UUID, *, name: str, account_type: str) -> AccountView:
        try:
            account = self._accounts.create(user_id, name=name, account_type=account_type)
        except IntegrityError as exc:
            if is_unique_violation(exc, ACCOUNT_NAME_INDEX):
                raise account_name_conflict() from None
            raise
        return AccountView(account, None, classify_freshness(None, utcnow()))

    def list_for_user(self, user_id: UUID, *, include_archived: bool) -> list[AccountView]:
        accounts = self._accounts.list_for_user(user_id, include_archived=include_archived)
        return self._with_anchors(user_id, accounts)

    def get(self, user_id: UUID, account_id: UUID) -> AccountView:
        account = self._accounts.get(user_id, account_id)
        if account is None:
            raise not_found("Account")
        return self._with_anchors(user_id, [account])[0]

    def update(self, user_id: UUID, account_id: UUID, changes: dict[str, Any]) -> AccountView:
        unexpected = set(changes) - UPDATABLE_FIELDS
        if unexpected:
            raise ValueError(f"not updatable: {sorted(unexpected)}")
        try:
            account = self._accounts.update(user_id, account_id, changes)
        except IntegrityError as exc:
            if is_unique_violation(exc, ACCOUNT_NAME_INDEX):
                raise account_name_conflict() from None
            raise
        if account is None:
            raise not_found("Account")
        return self._with_anchors(user_id, [account])[0]

    def _with_anchors(self, user_id: UUID, accounts: list[Account]) -> list[AccountView]:
        as_of: datetime = utcnow()
        latest = self._snapshots.latest_for_accounts(user_id, [a.id for a in accounts], as_of)
        views = []
        for account in accounts:
            anchor = latest.get(account.id)
            effective_at = anchor.normalized_effective_at if anchor else None
            views.append(AccountView(account, anchor, classify_freshness(effective_at, as_of)))
        return views
