"""Account-to-account transfers (ADR-0006: DB-enforced; ADR-0009: voided, never deleted).

A transfer is one ``app.transfers`` header plus exactly two legs in
``app.transactions``: ``TRANSFER_OUT`` (DEBIT, from-account) and
``TRANSFER_IN`` (CREDIT, to-account), with the header's amount, date and
status. The service always writes the header and both legs in the request's
single transaction; the deferred constraint trigger
``app.trg_verify_transfer_balance`` re-checks every touched transfer at COMMIT
(SQLSTATE ``FDE02``), so a partial or mismatched transfer can never be stored.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Final
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models.account import Account
from app.models.transaction import Transaction
from app.models.transfer import Transfer
from app.repositories.accounts import AccountRepository
from app.repositories.transactions import TransactionRepository
from app.repositories.transfers import TransferRepository
from app.services.errors import not_found
from app.services.transactions import account_archived

TRANSFER_ALREADY_VOIDED: Final = "TRANSFER_ALREADY_VOIDED"
MAX_TITLE_LENGTH: Final = 160


def transfer_already_voided() -> AppError:
    return AppError(
        status_code=409,
        code=TRANSFER_ALREADY_VOIDED,
        message="The transfer is already voided.",
    )


@dataclass(frozen=True, slots=True)
class NewTransfer:
    from_account_id: UUID
    to_account_id: UUID
    amount_inr: Decimal
    transfer_date: date
    transfer_time_at: datetime | None = None
    note: str | None = None


@dataclass(frozen=True, slots=True)
class TransferView:
    transfer: Transfer
    out_leg: Transaction | None
    in_leg: Transaction | None


def _leg_title(prefix: str, account: Account) -> str:
    return f"{prefix} {account.name}"[:MAX_TITLE_LENGTH]


class TransferService:
    def __init__(self, session: Session) -> None:
        self._accounts = AccountRepository(session)
        self._transfers = TransferRepository(session)
        self._transactions = TransactionRepository(session)

    def create(self, user_id: UUID, data: NewTransfer) -> TransferView:
        if data.from_account_id == data.to_account_id:
            raise ValueError("a transfer needs two different accounts")
        # Lock both accounts FOR SHARE in a fixed order (no lock-order deadlocks).
        accounts: dict[UUID, Account] = {}
        for account_id in sorted((data.from_account_id, data.to_account_id)):
            account = self._accounts.get(user_id, account_id, lock=True)
            if account is None:
                raise not_found("Account")
            accounts[account_id] = account
        if any(account.is_archived for account in accounts.values()):
            raise account_archived()
        source = accounts[data.from_account_id]
        target = accounts[data.to_account_id]

        transfer = self._transfers.create(
            user_id,
            {
                "from_account_id": data.from_account_id,
                "to_account_id": data.to_account_id,
                "amount_inr": data.amount_inr,
                "transfer_date": data.transfer_date,
                "transfer_time_at": data.transfer_time_at,
                "note": data.note,
            },
        )
        shared = {
            "transfer_id": transfer.id,
            "amount_inr": transfer.amount_inr,
            "txn_date": transfer.transfer_date,
            "txn_time_at": transfer.transfer_time_at,
            "note": transfer.note,
            "status": transfer.status,
        }
        out_leg = self._transactions.create(
            user_id,
            {
                **shared,
                "account_id": source.id,
                "txn_type": "TRANSFER_OUT",
                "direction": "DEBIT",
                "merchant_or_title": _leg_title("Transfer to", target),
            },
        )
        in_leg = self._transactions.create(
            user_id,
            {
                **shared,
                "account_id": target.id,
                "txn_type": "TRANSFER_IN",
                "direction": "CREDIT",
                "merchant_or_title": _leg_title("Transfer from", source),
            },
        )
        return TransferView(transfer, out_leg, in_leg)

    def list_for_user(
        self, user_id: UUID, *, include_voided: bool, limit: int, offset: int
    ) -> list[TransferView]:
        transfers = self._transfers.list_for_user(
            user_id, include_voided=include_voided, limit=limit, offset=offset
        )
        return self._with_legs(user_id, transfers)

    def void(self, user_id: UUID, transfer_id: UUID, *, void_reason: str | None) -> TransferView:
        """Void the header and both legs together; the trigger checks the pair at COMMIT."""
        transfer = self._transfers.void(user_id, transfer_id)
        if transfer is None:
            if not self._transfers.exists(user_id, transfer_id):
                raise not_found("Transfer")
            raise transfer_already_voided()
        self._transactions.void_transfer_legs(user_id, transfer_id, void_reason=void_reason)
        return self._with_legs(user_id, [transfer])[0]

    def _with_legs(self, user_id: UUID, transfers: list[Transfer]) -> list[TransferView]:
        legs = self._transactions.legs_for_transfers(user_id, [t.id for t in transfers])
        by_transfer: dict[UUID, dict[str, Transaction]] = {}
        for leg in legs:
            if leg.transfer_id is not None:
                by_transfer.setdefault(leg.transfer_id, {})[leg.txn_type] = leg
        return [
            TransferView(
                t,
                by_transfer.get(t.id, {}).get("TRANSFER_OUT"),
                by_transfer.get(t.id, {}).get("TRANSFER_IN"),
            )
            for t in transfers
        ]
