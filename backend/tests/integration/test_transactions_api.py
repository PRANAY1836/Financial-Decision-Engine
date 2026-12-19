"""Transactions, transfers and snapshot decisions end to end (Milestone 4).

JWT -> fde_api_role -> SET LOCAL ROLE fde_rls_user -> RLS, on PostgreSQL 16.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Connection, text

from app.main import create_app
from app.repositories.transactions import TransactionRepository
from tests.conftest import make_settings
from tests.integration.helpers import bearer
from tests.jwt_factory import FakeJwksEndpoint, SigningKey, rsa_signing_key

pytestmark = pytest.mark.usefixtures("clean_profiles")


@pytest.fixture(scope="module")
def key() -> SigningKey:
    return rsa_signing_key("it-m4-transactions")


@pytest.fixture
def app(db_env: dict[str, str], key: SigningKey) -> FastAPI:
    settings = make_settings(DATABASE_URL=db_env["DATABASE_URL"])
    return create_app(settings, jwks_fetcher=FakeJwksEndpoint(keys=[key]))


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


class User:
    def __init__(self, client: TestClient, key: SigningKey) -> None:
        self.id = str(uuid.uuid4())
        self._client = client
        self.headers = bearer(key, self.id)

    def request(self, method: str, path: str, body: Any = None, **kwargs: Any) -> Any:
        return self._client.request(
            method, f"/api/v1{path}", headers=self.headers, json=body, **kwargs
        )

    def get(self, path: str, **kwargs: Any) -> Any:
        return self.request("GET", path, **kwargs)

    def post(self, path: str, body: Any = None) -> Any:
        return self.request("POST", path, body)

    def patch(self, path: str, body: Any) -> Any:
        return self.request("PATCH", path, body)

    def put(self, path: str, body: Any) -> Any:
        return self.request("PUT", path, body)

    def account(self, name: str = "HDFC Savings") -> str:
        response = self.post("/accounts", {"name": name, "account_type": "BANK_SAVINGS"})
        assert response.status_code == 201, response.text
        return str(response.json()["id"])

    def category(self, name: str, kind: str = "EXPENSE") -> str:
        response = self.post("/categories", {"name": name, "kind": kind})
        assert response.status_code == 201, response.text
        return str(response.json()["id"])

    def expense(self, account_id: str, **body: Any) -> Any:
        payload: dict[str, Any] = {
            "account_id": account_id,
            "txn_type": "EXPENSE",
            "amount_inr": "120.50",
            "txn_date": "2026-03-01",
            "merchant_or_title": "Groceries",
        }
        payload.update(body)
        return self.post("/transactions", payload)

    def transfer(self, from_id: str, to_id: str, **body: Any) -> Any:
        payload: dict[str, Any] = {
            "from_account_id": from_id,
            "to_account_id": to_id,
            "amount_inr": "5000.00",
            "transfer_date": "2026-03-05",
        }
        payload.update(body)
        return self.post("/transfers", payload)


@pytest.fixture
def alice(client: TestClient, key: SigningKey) -> User:
    return User(client, key)


@pytest.fixture
def bob(client: TestClient, key: SigningKey) -> User:
    return User(client, key)


def assert_error(response: Any, status: int, code: str) -> None:
    assert response.status_code == status, response.text
    body = response.json()
    assert body["error"]["code"] == code
    assert set(body["error"]) == {"code", "message", "details", "request_id"}


def rows(admin_conn: Connection, table: str, user_id: str) -> list[Any]:
    admin_conn.rollback()
    result = admin_conn.execute(
        text(f"SELECT * FROM app.{table} WHERE user_id = :u ORDER BY created_at, id"),  # noqa: S608
        {"u": user_id},
    ).all()
    admin_conn.rollback()
    return list(result)


# --- transactions ------------------------------------------------------------------------------


def test_create_expense_income_refund(alice: User, admin_conn: Connection) -> None:
    account = alice.account()
    food = alice.category("Food")
    salary = alice.category("Salary", "INCOME")

    expense = alice.expense(
        account,
        category_id=food,
        txn_time_at="2026-03-01T14:30:00+05:30",
        merchant_or_title="  Big Basket ",
        note="  weekly ",
    )
    assert expense.status_code == 201, expense.text
    body = expense.json()
    assert body["txn_type"] == "EXPENSE"
    assert body["direction"] == "DEBIT"
    assert body["amount_inr"] == "120.50"
    assert body["txn_time_at"] == "2026-03-01T09:00:00Z"
    assert body["merchant_or_title"] == "Big Basket"
    assert body["note"] == "weekly"
    assert body["status"] == "POSTED"
    assert body["transfer_id"] is None
    assert body["voided_at"] is None
    assert body["created_at"].endswith("Z")

    income = alice.expense(account, txn_type="INCOME", category_id=salary, amount_inr="90000")
    assert income.status_code == 201, income.text
    assert (income.json()["direction"], income.json()["amount_inr"]) == ("CREDIT", "90000.00")
    refund = alice.expense(account, txn_type="REFUND", category_id=food, status="PENDING")
    assert refund.status_code == 201, refund.text
    assert (refund.json()["direction"], refund.json()["status"]) == ("CREDIT", "PENDING")
    uncategorised = alice.expense(account)
    assert uncategorised.status_code == 201
    assert uncategorised.json()["category_id"] is None

    stored = rows(admin_conn, "transactions", alice.id)
    assert len(stored) == 4
    assert {str(r.user_id) for r in stored} == {alice.id}


@pytest.mark.parametrize(
    "override",
    [
        {"txn_type": "TRANSFER_OUT"},
        {"txn_type": "TRANSFER_IN"},
        {"direction": "CREDIT"},  # derived, never accepted
        {"amount_inr": "0"},
        {"amount_inr": "-5"},
        {"amount_inr": 12.5},  # floats are rejected: strict Decimal strings
        {"amount_inr": "1.005"},
        {"amount_inr": "1000000000000.00"},
        {"status": "VOIDED"},
        {"txn_date": "1999-12-31"},
        {"merchant_or_title": "   "},
        {"merchant_or_title": "x" * 161},
        {"note": "x" * 281},
        {"txn_time_at": "2026-03-01T10:00:00"},  # naive datetime
        {"user_id": str(uuid.uuid4())},
    ],
)
def test_create_validation(alice: User, override: dict[str, Any]) -> None:
    account = alice.account()
    assert_error(alice.expense(account, **override), 422, "VALIDATION_ERROR")


def test_create_checks_account_and_category(alice: User, bob: User) -> None:
    account = alice.account()
    archived = alice.account("Old")
    assert alice.patch(f"/accounts/{archived}", {"is_archived": True}).status_code == 200
    salary = alice.category("Salary", "INCOME")
    food = alice.category("Food")
    old_category = alice.category("Old food")
    assert alice.patch(f"/categories/{old_category}", {"is_archived": True}).status_code == 200
    bobs_account = bob.account()
    bobs_category = bob.category("Bob food")

    assert_error(alice.expense(str(uuid.uuid4())), 404, "NOT_FOUND")
    assert_error(alice.expense(bobs_account), 404, "NOT_FOUND")
    assert_error(alice.expense(archived), 409, "ACCOUNT_ARCHIVED")
    assert_error(alice.expense(account, category_id=str(uuid.uuid4())), 404, "NOT_FOUND")
    assert_error(alice.expense(account, category_id=bobs_category), 404, "NOT_FOUND")
    assert_error(alice.expense(account, category_id=old_category), 409, "CATEGORY_ARCHIVED")
    assert_error(alice.expense(account, category_id=salary), 422, "CATEGORY_KIND_MISMATCH")
    assert_error(
        alice.expense(account, txn_type="REFUND", category_id=salary), 422, "CATEGORY_KIND_MISMATCH"
    )
    assert_error(
        alice.expense(account, txn_type="INCOME", category_id=food), 422, "CATEGORY_KIND_MISMATCH"
    )


def test_list_filters_order_and_paging(alice: User) -> None:
    a = alice.account("A")
    b = alice.account("B")
    food = alice.category("Food")
    ids = {
        "a1": alice.expense(a, txn_date="2026-03-01").json()["id"],
        "a2": alice.expense(a, txn_date="2026-03-03", category_id=food).json()["id"],
        "b1": alice.expense(b, txn_date="2026-03-02", txn_type="INCOME").json()["id"],
        "b2": alice.expense(b, txn_date="2026-03-03", status="PENDING").json()["id"],
    }
    voided = alice.post(f"/transactions/{ids['a1']}/void").json()["id"]

    listed = alice.get("/transactions")
    assert listed.status_code == 200
    # Newest txn_date first; same date: most recently created first.
    assert [t["id"] for t in listed.json()] == [ids["b2"], ids["a2"], ids["b1"]]

    def listed_ids(**params: Any) -> list[str]:
        response = alice.get("/transactions", params=params)
        assert response.status_code == 200, response.text
        return [t["id"] for t in response.json()]

    assert listed_ids(include_voided=True) == [ids["b2"], ids["a2"], ids["b1"], voided]
    assert listed_ids(account_id=a) == [ids["a2"]]
    assert listed_ids(account_id=a, include_voided=True) == [ids["a2"], voided]
    assert listed_ids(category_id=food) == [ids["a2"]]
    assert listed_ids(txn_type="INCOME") == [ids["b1"]]
    assert listed_ids(status="PENDING") == [ids["b2"]]
    assert listed_ids(status="VOIDED") == [voided]  # an explicit status wins
    assert listed_ids(from_date="2026-03-02", to_date="2026-03-02") == [ids["b1"]]
    assert listed_ids(from_date="2026-03-03") == [ids["b2"], ids["a2"]]
    assert listed_ids(to_date="2026-03-01", include_voided=True) == [voided]
    assert listed_ids(limit=2) == [ids["b2"], ids["a2"]]
    assert listed_ids(limit=2, offset=2) == [ids["b1"]]
    assert listed_ids(account_id=str(uuid.uuid4())) == []

    for params in (
        {"limit": 0},
        {"limit": 201},
        {"offset": -1},
        {"account_id": "nope"},
        {"txn_type": "PAYMENT"},
        {"from_date": "2026-03-05", "to_date": "2026-03-01"},
    ):
        assert_error(alice.get("/transactions", params=params), 422, "VALIDATION_ERROR")


def test_get_and_patch(alice: User) -> None:
    account = alice.account()
    food = alice.category("Food")
    travel = alice.category("Travel")
    salary = alice.category("Salary", "INCOME")
    created = alice.expense(account, category_id=food, note="x").json()

    single = alice.get(f"/transactions/{created['id']}")
    assert single.status_code == 200
    assert single.json() == created

    patched = alice.patch(
        f"/transactions/{created['id']}",
        {
            "amount_inr": "75.25",
            "category_id": travel,
            "txn_date": "2026-02-28",
            "merchant_or_title": "Metro",
            "status": "PENDING",
            "note": None,
        },
    )
    assert patched.status_code == 200, patched.text
    body = patched.json()
    assert (body["amount_inr"], body["category_id"], body["txn_date"]) == (
        "75.25",
        travel,
        "2026-02-28",
    )
    assert (body["merchant_or_title"], body["status"], body["note"]) == ("Metro", "PENDING", None)
    assert body["updated_at"] >= created["updated_at"]
    assert body["txn_type"] == "EXPENSE"
    cleared = alice.patch(f"/transactions/{created['id']}", {"category_id": None})
    assert cleared.json()["category_id"] is None

    path = f"/transactions/{created['id']}"
    assert_error(alice.patch(path, {}), 422, "VALIDATION_ERROR")
    assert_error(alice.patch(path, {"amount_inr": None}), 422, "VALIDATION_ERROR")
    assert_error(alice.patch(path, {"status": "VOIDED"}), 422, "VALIDATION_ERROR")
    assert_error(alice.patch(path, {"txn_type": "INCOME"}), 422, "VALIDATION_ERROR")
    assert_error(alice.patch(path, {"account_id": account}), 422, "VALIDATION_ERROR")
    assert_error(alice.patch(path, {"category_id": salary}), 422, "CATEGORY_KIND_MISMATCH")
    assert_error(alice.patch(path, {"category_id": str(uuid.uuid4())}), 404, "NOT_FOUND")


def test_patch_and_void_still_work_on_archived_account(alice: User) -> None:
    account = alice.account()
    created = alice.expense(account).json()
    assert alice.patch(f"/accounts/{account}", {"is_archived": True}).status_code == 200
    patched = alice.patch(f"/transactions/{created['id']}", {"note": "late fix"})
    assert patched.status_code == 200, patched.text
    voided = alice.post(f"/transactions/{created['id']}/void")
    assert voided.status_code == 200, voided.text


def test_void_transaction(alice: User, admin_conn: Connection) -> None:
    account = alice.account()
    first = alice.expense(account).json()
    second = alice.expense(account).json()

    voided = alice.post(f"/transactions/{first['id']}/void", {"void_reason": "  duplicate "})
    assert voided.status_code == 200, voided.text
    body = voided.json()
    assert body["status"] == "VOIDED"
    assert body["void_reason"] == "duplicate"
    assert body["voided_at"].endswith("Z")
    plain = alice.post(f"/transactions/{second['id']}/void")
    assert plain.status_code == 200
    assert plain.json()["void_reason"] is None

    assert_error(alice.post(f"/transactions/{first['id']}/void"), 409, "TRANSACTION_ALREADY_VOIDED")
    assert_error(
        alice.patch(f"/transactions/{first['id']}", {"note": "x"}), 409, "TRANSACTION_VOIDED"
    )
    assert_error(
        alice.post(f"/transactions/{second['id']}/void", {"void_reason": "x" * 201}),
        422,
        "VALIDATION_ERROR",
    )
    # Voided, never deleted.
    assert len(rows(admin_conn, "transactions", alice.id)) == 2


def test_transfer_legs_are_managed_separately(alice: User) -> None:
    a = alice.account("A")
    b = alice.account("B")
    transfer = alice.transfer(a, b).json()
    for leg_id in (transfer["out_transaction_id"], transfer["in_transaction_id"]):
        assert_error(
            alice.patch(f"/transactions/{leg_id}", {"note": "x"}),
            409,
            "TRANSFER_MANAGED_SEPARATELY",
        )
        assert_error(alice.post(f"/transactions/{leg_id}/void"), 409, "TRANSFER_MANAGED_SEPARATELY")
    legs = alice.get("/transactions", params={"txn_type": "TRANSFER_OUT"}).json()
    assert [leg["id"] for leg in legs] == [transfer["out_transaction_id"]]


# --- transfers ---------------------------------------------------------------------------------


def test_create_transfer_writes_header_and_two_legs(alice: User, admin_conn: Connection) -> None:
    a = alice.account("HDFC")
    b = alice.account("ICICI")
    created = alice.transfer(a, b, note=" rent pot ", transfer_time_at="2026-03-05T08:00:00Z")
    assert created.status_code == 201, created.text
    body = created.json()
    assert (body["from_account_id"], body["to_account_id"]) == (a, b)
    assert (body["amount_inr"], body["transfer_date"], body["status"]) == (
        "5000.00",
        "2026-03-05",
        "POSTED",
    )
    assert body["note"] == "rent pot"
    assert body["transfer_time_at"] == "2026-03-05T08:00:00Z"

    legs = {
        t["txn_type"]: t
        for t in alice.get("/transactions", params={"account_id": a}).json()
        + alice.get("/transactions", params={"account_id": b}).json()
    }
    out_leg = legs["TRANSFER_OUT"]
    in_leg = legs["TRANSFER_IN"]
    assert (out_leg["id"], in_leg["id"]) == (body["out_transaction_id"], body["in_transaction_id"])
    assert (out_leg["account_id"], out_leg["direction"]) == (a, "DEBIT")
    assert (in_leg["account_id"], in_leg["direction"]) == (b, "CREDIT")
    for leg in (out_leg, in_leg):
        assert leg["transfer_id"] == body["id"]
        assert (leg["amount_inr"], leg["txn_date"], leg["status"]) == (
            "5000.00",
            "2026-03-05",
            "POSTED",
        )
        assert leg["category_id"] is None
    assert out_leg["merchant_or_title"] == "Transfer to ICICI"
    assert in_leg["merchant_or_title"] == "Transfer from HDFC"

    assert len(rows(admin_conn, "transfers", alice.id)) == 1
    assert len(rows(admin_conn, "transactions", alice.id)) == 2


def test_transfer_validation_and_ownership(alice: User, bob: User, admin_conn: Connection) -> None:
    a = alice.account("A")
    b = alice.account("B")
    archived = alice.account("Old")
    assert alice.patch(f"/accounts/{archived}", {"is_archived": True}).status_code == 200
    bobs = bob.account()

    assert_error(alice.transfer(a, a), 422, "VALIDATION_ERROR")
    assert_error(alice.transfer(a, b, amount_inr="0.00"), 422, "VALIDATION_ERROR")
    assert_error(alice.transfer(a, b, amount_inr=10.5), 422, "VALIDATION_ERROR")
    assert_error(alice.transfer(a, b, status="VOIDED"), 422, "VALIDATION_ERROR")
    assert_error(alice.transfer(a, str(uuid.uuid4())), 404, "NOT_FOUND")
    assert_error(alice.transfer(bobs, a), 404, "NOT_FOUND")
    assert_error(alice.transfer(a, bobs), 404, "NOT_FOUND")
    assert_error(alice.transfer(a, archived), 409, "ACCOUNT_ARCHIVED")
    assert_error(alice.transfer(archived, a), 409, "ACCOUNT_ARCHIVED")
    assert rows(admin_conn, "transfers", alice.id) == []
    assert rows(admin_conn, "transactions", alice.id) == []


def test_list_and_void_transfer(alice: User, bob: User, admin_conn: Connection) -> None:
    a = alice.account("A")
    b = alice.account("B")
    older = alice.transfer(a, b, transfer_date="2026-03-01").json()
    newer = alice.transfer(b, a, transfer_date="2026-03-02", amount_inr="10.00").json()

    listed = alice.get("/transfers")
    assert listed.status_code == 200
    assert [t["id"] for t in listed.json()] == [newer["id"], older["id"]]
    assert listed.json()[1] == older
    assert [t["id"] for t in alice.get("/transfers", params={"limit": 1}).json()] == [newer["id"]]
    assert [t["id"] for t in alice.get("/transfers", params={"offset": 1}).json()] == [older["id"]]
    assert_error(alice.get("/transfers", params={"limit": 201}), 422, "VALIDATION_ERROR")
    assert bob.get("/transfers").json() == []

    assert_error(bob.post(f"/transfers/{older['id']}/void"), 404, "NOT_FOUND")
    assert_error(alice.post(f"/transfers/{uuid.uuid4()}/void"), 404, "NOT_FOUND")
    assert_error(alice.post("/transfers/not-a-uuid/void"), 404, "NOT_FOUND")

    voided = alice.post(f"/transfers/{older['id']}/void", {"void_reason": "wrong account"})
    assert voided.status_code == 200, voided.text
    assert voided.json()["status"] == "VOIDED"
    assert voided.json()["voided_at"].endswith("Z")
    assert_error(alice.post(f"/transfers/{older['id']}/void"), 409, "TRANSFER_ALREADY_VOIDED")

    assert [t["id"] for t in alice.get("/transfers").json()] == [newer["id"]]
    both = alice.get("/transfers", params={"include_voided": True}).json()
    assert [t["id"] for t in both] == [newer["id"], older["id"]]

    admin_conn.rollback()
    legs = admin_conn.execute(
        text("SELECT status, void_reason FROM app.transactions WHERE transfer_id = :id"),
        {"id": older["id"]},
    ).all()
    admin_conn.rollback()
    assert sorted(tuple(r) for r in legs) == [("VOIDED", "wrong account")] * 2
    # Voided legs disappear from the default transaction list, too.
    assert len(alice.get("/transactions").json()) == 2


def test_inconsistent_transfer_is_rejected_at_commit(
    alice: User, admin_conn: Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A service bug that writes only one leg is caught by the deferred validator."""
    a = alice.account("A")
    b = alice.account("B")
    original = TransactionRepository.create

    def drop_in_leg(self: TransactionRepository, user_id: Any, values: dict[str, Any]) -> Any:
        if values["txn_type"] == "TRANSFER_IN":
            return original(
                self,
                user_id,
                {**values, "txn_type": "EXPENSE", "transfer_id": None, "direction": "DEBIT"},
            )
        return original(self, user_id, values)

    monkeypatch.setattr(TransactionRepository, "create", drop_in_leg)
    response = alice.transfer(a, b)
    assert_error(response, 500, "TRANSFER_INTEGRITY_VIOLATION")
    # The whole request rolled back: no header, no legs, not even the stray expense.
    assert rows(admin_conn, "transfers", alice.id) == []
    assert rows(admin_conn, "transactions", alice.id) == []


def test_half_voided_transfer_is_rejected_at_commit(
    alice: User, admin_conn: Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    a = alice.account("A")
    b = alice.account("B")
    transfer = alice.transfer(a, b).json()
    monkeypatch.setattr(TransactionRepository, "void_transfer_legs", lambda *_a, **_k: None)
    assert_error(
        alice.post(f"/transfers/{transfer['id']}/void"), 500, "TRANSFER_INTEGRITY_VIOLATION"
    )
    assert [r.status for r in rows(admin_conn, "transfers", alice.id)] == ["POSTED"]
    assert [r.status for r in rows(admin_conn, "transactions", alice.id)] == ["POSTED", "POSTED"]


# --- snapshot decisions ------------------------------------------------------------------------


def _snapshot(user: User, account_id: str) -> str:
    response = user.post(
        f"/accounts/{account_id}/snapshots",
        {"balance_inr": "1000.00", "boundary_mode": "END_OF_DAY", "snapshot_date": "2026-03-01"},
    )
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def test_record_and_list_decisions(alice: User, admin_conn: Connection) -> None:
    account = alice.account()
    snapshot = _snapshot(alice, account)
    first = alice.expense(account).json()["id"]
    second = alice.expense(account).json()["id"]
    base = f"/accounts/{account}/snapshots/{snapshot}/decisions"

    assert alice.get(base).json() == []
    recorded = alice.put(f"{base}/{first}", {"decision": "INCLUDED_IN_SNAPSHOT"})
    assert recorded.status_code == 200, recorded.text
    body = recorded.json()
    assert (body["account_id"], body["snapshot_id"], body["transaction_id"]) == (
        account,
        snapshot,
        first,
    )
    assert (body["decision"], body["reason"]) == ("INCLUDED_IN_SNAPSHOT", None)

    replaced = alice.put(
        f"{base}/{first}", {"decision": "EXCLUDED_FROM_SNAPSHOT", "reason": " after cutoff "}
    )
    assert replaced.status_code == 200
    assert replaced.json()["id"] == body["id"]
    assert (replaced.json()["decision"], replaced.json()["reason"]) == (
        "EXCLUDED_FROM_SNAPSHOT",
        "after cutoff",
    )
    alice.post(f"/transactions/{second}/void")
    on_voided = alice.put(f"{base}/{second}", {"decision": "EXCLUDED_FROM_SNAPSHOT"})
    assert on_voided.status_code == 200

    listed = alice.get(base).json()
    assert [d["transaction_id"] for d in listed] == [first, second]
    assert len(rows(admin_conn, "snapshot_transaction_decisions", alice.id)) == 2

    for bad in ({"decision": "MAYBE"}, {}, {"decision": "INCLUDED_IN_SNAPSHOT", "x": 1}):
        assert_error(alice.put(f"{base}/{first}", bad), 422, "VALIDATION_ERROR")


def test_decisions_reject_other_accounts_and_users(alice: User, bob: User) -> None:
    a = alice.account("A")
    b = alice.account("B")
    snapshot_a = _snapshot(alice, a)
    snapshot_b = _snapshot(alice, b)
    txn_a = alice.expense(a).json()["id"]
    txn_b = alice.expense(b).json()["id"]
    body = {"decision": "INCLUDED_IN_SNAPSHOT"}

    # Transaction on another account than the snapshot / snapshot under the wrong account.
    assert_error(
        alice.put(f"/accounts/{a}/snapshots/{snapshot_a}/decisions/{txn_b}", body), 404, "NOT_FOUND"
    )
    assert_error(
        alice.put(f"/accounts/{b}/snapshots/{snapshot_a}/decisions/{txn_b}", body), 404, "NOT_FOUND"
    )
    assert_error(alice.get(f"/accounts/{a}/snapshots/{snapshot_b}/decisions"), 404, "NOT_FOUND")
    assert_error(
        alice.put(f"/accounts/{a}/snapshots/{snapshot_a}/decisions/{uuid.uuid4()}", body),
        404,
        "NOT_FOUND",
    )
    assert_error(
        alice.put(f"/accounts/{a}/snapshots/bad/decisions/{txn_a}", body), 404, "NOT_FOUND"
    )
    # Another user's ids are indistinguishable from unknown ones.
    bobs_account = bob.account()
    assert_error(
        bob.put(f"/accounts/{a}/snapshots/{snapshot_a}/decisions/{txn_a}", body), 404, "NOT_FOUND"
    )
    assert_error(bob.get(f"/accounts/{a}/snapshots/{snapshot_a}/decisions"), 404, "NOT_FOUND")
    assert_error(
        bob.put(f"/accounts/{bobs_account}/snapshots/{snapshot_a}/decisions/{txn_a}", body),
        404,
        "NOT_FOUND",
    )


# --- isolation and lockout ---------------------------------------------------------------------


def test_other_users_transactions_are_404(alice: User, bob: User) -> None:
    account = alice.account()
    txn = alice.expense(account).json()["id"]
    assert bob.get("/transactions").json() == []
    assert bob.get("/transactions", params={"account_id": account}).json() == []
    assert_error(bob.get(f"/transactions/{txn}"), 404, "NOT_FOUND")
    assert_error(bob.patch(f"/transactions/{txn}", {"note": "x"}), 404, "NOT_FOUND")
    assert_error(bob.post(f"/transactions/{txn}/void"), 404, "NOT_FOUND")
    assert_error(bob.get("/transactions/not-a-uuid"), 404, "NOT_FOUND")
    assert alice.get(f"/transactions/{txn}").json()["status"] == "POSTED"


def test_unauthenticated_requests_are_rejected(client: TestClient) -> None:
    for method, path in (
        ("GET", "/api/v1/transactions"),
        ("POST", "/api/v1/transactions"),
        ("GET", "/api/v1/transfers"),
        ("POST", "/api/v1/transfers"),
    ):
        assert client.request(method, path).status_code == 401, (method, path)


def test_deletion_lockout_blocks_every_m4_route(alice: User, admin_conn: Connection) -> None:
    a = alice.account("A")
    b = alice.account("B")
    snapshot = _snapshot(alice, a)
    txn = alice.expense(a).json()["id"]
    transfer = alice.transfer(a, b).json()["id"]

    admin_conn.rollback()
    admin_conn.execute(
        text("UPDATE app.user_profiles SET deletion_requested_at = now() WHERE user_id = :u"),
        {"u": alice.id},
    )
    admin_conn.commit()

    decisions = f"/accounts/{a}/snapshots/{snapshot}/decisions"
    calls: list[tuple[str, str, Any]] = [
        ("GET", "/transactions", None),
        (
            "POST",
            "/transactions",
            {
                "account_id": a,
                "txn_type": "EXPENSE",
                "amount_inr": "1.00",
                "txn_date": "2026-03-01",
                "merchant_or_title": "x",
            },
        ),
        ("GET", f"/transactions/{txn}", None),
        ("PATCH", f"/transactions/{txn}", {"note": "x"}),
        ("POST", f"/transactions/{txn}/void", None),
        ("GET", "/transfers", None),
        (
            "POST",
            "/transfers",
            {
                "from_account_id": a,
                "to_account_id": b,
                "amount_inr": "1.00",
                "transfer_date": "2026-03-01",
            },
        ),
        ("POST", f"/transfers/{transfer}/void", None),
        ("GET", decisions, None),
        ("PUT", f"{decisions}/{txn}", {"decision": "INCLUDED_IN_SNAPSHOT"}),
    ]
    for method, path, body in calls:
        assert_error(alice.request(method, path, body), 403, "ACCOUNT_DELETION_IN_PROGRESS")

    assert len(rows(admin_conn, "transactions", alice.id)) == 3
    assert [r.status for r in rows(admin_conn, "transactions", alice.id)] == ["POSTED"] * 3
    assert len(rows(admin_conn, "transfers", alice.id)) == 1
    assert rows(admin_conn, "snapshot_transaction_decisions", alice.id) == []
