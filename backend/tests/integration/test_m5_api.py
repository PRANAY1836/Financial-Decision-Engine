"""Budgets, recurring rules, scheduled occurrences and settlement end to end (Milestone 5).

JWT -> fde_api_role -> SET LOCAL ROLE fde_rls_user -> RLS, on PostgreSQL 16.
The service clock is pinned (``app.services.clock.utcnow``) so ``d0`` and the
materialization window are deterministic.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Connection, text

from app.main import create_app
from app.services import clock
from tests.conftest import make_settings
from tests.integration.helpers import bearer
from tests.jwt_factory import FakeJwksEndpoint, SigningKey, rsa_signing_key

pytestmark = pytest.mark.usefixtures("clean_profiles")

# 2026-03-15 11:30 in Asia/Kolkata (the default profile timezone): d0 = 2026-03-15.
NOW = datetime(2026, 3, 15, 6, 0, tzinfo=UTC)
D0 = date(2026, 3, 15)


@pytest.fixture(scope="module")
def key() -> SigningKey:
    return rsa_signing_key("it-m5-budgets-recurring")


@pytest.fixture(autouse=True)
def pinned_clock(monkeypatch: pytest.MonkeyPatch) -> list[datetime]:
    now = [NOW]
    monkeypatch.setattr(clock, "utcnow", lambda: now[0])
    return now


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

    def delete(self, path: str) -> Any:
        return self.request("DELETE", path)

    def account(self, name: str = "HDFC Savings") -> str:
        response = self.post("/accounts", {"name": name, "account_type": "BANK_SAVINGS"})
        assert response.status_code == 201, response.text
        return str(response.json()["id"])

    def category(self, name: str, kind: str = "EXPENSE") -> str:
        response = self.post("/categories", {"name": name, "kind": kind})
        assert response.status_code == 201, response.text
        return str(response.json()["id"])

    def txn(self, account_id: str, **body: Any) -> str:
        payload: dict[str, Any] = {
            "account_id": account_id,
            "txn_type": "EXPENSE",
            "amount_inr": "100.00",
            "txn_date": "2026-03-01",
            "merchant_or_title": "Shop",
        }
        payload.update(body)
        response = self.post("/transactions", payload)
        assert response.status_code == 201, response.text
        return str(response.json()["id"])

    def rule(self, account_id: str, **body: Any) -> Any:
        payload: dict[str, Any] = {
            "account_id": account_id,
            "title": "Rent",
            "rule_type": "EXPENSE",
            "amount_inr": "25000.00",
            "cadence": "MONTHLY",
            "anchor_date": "2026-01-31",
        }
        payload.update(body)
        return self.post("/recurring-rules", payload)

    def one_off(self, account_id: str, **body: Any) -> Any:
        payload: dict[str, Any] = {
            "account_id": account_id,
            "title": "Rent",
            "occurrence_type": "EXPENSE",
            "expected_date": "2026-03-01",
            "expected_amount_inr": "25000.00",
        }
        payload.update(body)
        return self.post("/occurrences", payload)

    def occurrences(self, **params: Any) -> list[dict[str, Any]]:
        response = self.get("/occurrences", params={"limit": 200, **params})
        assert response.status_code == 200, response.text
        result: list[dict[str, Any]] = response.json()
        return result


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


def admin_rows(admin_conn: Connection, sql: str, **params: Any) -> list[Any]:
    admin_conn.rollback()
    result = list(admin_conn.execute(text(sql), params).all())
    admin_conn.rollback()
    return result


# --- budgets ---------------------------------------------------------------------------------


def test_budget_upsert_and_spent_with_refund_netting(alice: User) -> None:
    account = alice.account()
    food = alice.category("Food")
    travel = alice.category("Travel")

    created = alice.put(f"/budgets/{food}/2026-03", {"limit_inr": "1000"})
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["month"] == "2026-03"
    assert body["month_start"] == "2026-03-01"
    assert (body["limit_inr"], body["spent_inr"], body["remaining_inr"]) == (
        "1000.00",
        "0.00",
        "1000.00",
    )
    assert (body["utilization_pct"], body["is_over_budget"]) == ("0.00", False)
    assert body["category_name"] == "Food"
    assert body["created_at"].endswith("Z")

    # Counted: EXPENSE 300.10 + 450.00 (incl. PENDING), minus REFUND 50.05.
    alice.txn(account, category_id=food, amount_inr="300.10", txn_date="2026-03-01")
    alice.txn(
        account, category_id=food, amount_inr="450.00", txn_date="2026-03-31", status="PENDING"
    )
    alice.txn(account, category_id=food, txn_type="REFUND", amount_inr="50.05")
    # Ignored: voided, other month, other category, uncategorized.
    voided = alice.txn(account, category_id=food, amount_inr="999.00")
    assert alice.post(f"/transactions/{voided}/void").status_code == 200
    alice.txn(account, category_id=food, amount_inr="70.00", txn_date="2026-04-01")
    alice.txn(account, category_id=food, amount_inr="70.00", txn_date="2026-02-28")
    alice.txn(account, category_id=travel, amount_inr="70.00")
    alice.txn(account, amount_inr="70.00")

    updated = alice.put(f"/budgets/{food}/2026-03", {"limit_inr": "600.00"})
    assert updated.status_code == 200, updated.text
    again = updated.json()
    assert again["id"] == body["id"]  # upsert, not a second row
    assert (again["spent_inr"], again["remaining_inr"]) == ("700.05", "-100.05")
    assert (again["utilization_pct"], again["is_over_budget"]) == ("116.68", True)

    listed = alice.get("/budgets", params={"month": "2026-03"})
    assert listed.status_code == 200
    assert [b["id"] for b in listed.json()] == [body["id"]]
    assert alice.get("/budgets", params={"month": "2026-04"}).json() == []


def test_budget_validation(alice: User, bob: User) -> None:
    salary = alice.category("Salary", "INCOME")
    food = alice.category("Food")
    old = alice.category("Old")
    assert alice.patch(f"/categories/{old}", {"is_archived": True}).status_code == 200
    bobs = bob.category("Bob food")

    assert_error(
        alice.put(f"/budgets/{salary}/2026-03", {"limit_inr": "1.00"}),
        422,
        "BUDGET_CATEGORY_MUST_BE_EXPENSE",
    )
    assert_error(
        alice.put(f"/budgets/{old}/2026-03", {"limit_inr": "1.00"}), 409, "CATEGORY_ARCHIVED"
    )
    assert_error(alice.put(f"/budgets/{bobs}/2026-03", {"limit_inr": "1.00"}), 404, "NOT_FOUND")
    assert_error(alice.put("/budgets/not-a-uuid/2026-03", {"limit_inr": "1.00"}), 404, "NOT_FOUND")
    for month in ("2026-13", "2026-3", "1999-12", "26-03", "2026-03-01"):
        assert_error(
            alice.put(f"/budgets/{food}/{month}", {"limit_inr": "1.00"}), 422, "VALIDATION_ERROR"
        )
    for limit in ("0", "-1.00", 1.5, "1.001"):
        assert_error(
            alice.put(f"/budgets/{food}/2026-03", {"limit_inr": limit}), 422, "VALIDATION_ERROR"
        )
    assert_error(alice.get("/budgets"), 422, "VALIDATION_ERROR")
    assert_error(alice.get("/budgets", params={"month": "2026-00"}), 422, "VALIDATION_ERROR")


def test_budget_delete(alice: User, bob: User, admin_conn: Connection) -> None:
    food = alice.category("Food")
    budget = alice.put(f"/budgets/{food}/2026-03", {"limit_inr": "100.00"}).json()["id"]

    assert_error(bob.delete(f"/budgets/{budget}"), 404, "NOT_FOUND")
    assert_error(alice.delete("/budgets/nope"), 404, "NOT_FOUND")
    deleted = alice.delete(f"/budgets/{budget}")
    assert deleted.status_code == 204
    assert deleted.content == b""
    assert_error(alice.delete(f"/budgets/{budget}"), 404, "NOT_FOUND")
    assert admin_rows(admin_conn, "SELECT id FROM app.budgets WHERE user_id = :u", u=alice.id) == []


# --- recurring rules ---------------------------------------------------------------------------

# MONTHLY from 2026-01-31, window [2026-02-12, 2027-03-22] (d0 - 31d .. d0 + 372d).
EXPECTED_RENT_DATES = [
    "2026-02-28",
    "2026-03-31",
    "2026-04-30",
    "2026-05-31",
    "2026-06-30",
    "2026-07-31",
    "2026-08-31",
    "2026-09-30",
    "2026-10-31",
    "2026-11-30",
    "2026-12-31",
    "2027-01-31",
    "2027-02-28",
]


def test_rule_creation_materializes_clamped_dates(alice: User) -> None:
    account = alice.account()
    rent = alice.category("Rent")
    created = alice.rule(account, category_id=rent, note="  flat 4B ")
    assert created.status_code == 201, created.text
    rule = created.json()
    assert rule["materialized"] == {"created": 13, "updated": 0, "skipped": 0}
    assert (rule["certainty"], rule["is_active"], rule["note"]) == (None, True, "flat 4B")

    occurrences = alice.occurrences(rule_id=rule["id"])
    assert [o["expected_date"] for o in occurrences] == EXPECTED_RENT_DATES
    first = occurrences[0]
    assert first["status"] == "PENDING"
    assert first["is_overdue"] is True  # 2026-02-28 < d0
    assert occurrences[1]["is_overdue"] is False
    assert (first["expected_amount_inr"], first["category_id"], first["title"]) == (
        "25000.00",
        rent,
        "Rent",
    )
    assert first["occurrence_type"] == "EXPENSE"

    # Re-materializing changes nothing.
    again = alice.patch(f"/recurring-rules/{rule['id']}", {"note": "flat 4C"})
    assert again.status_code == 200, again.text
    assert again.json()["materialized"] == {"created": 0, "updated": 0, "skipped": 0}
    assert len(alice.occurrences(rule_id=rule["id"])) == 13


def test_window_moves_with_the_clock_without_duplicates(
    alice: User, pinned_clock: list[datetime]
) -> None:
    account = alice.account()
    rule = alice.rule(account, cadence="WEEKLY", anchor_date="2026-03-15").json()
    first_count = rule["materialized"]["created"]
    assert first_count == 54  # 2026-03-15 .. 2027-03-21, every 7 days

    pinned_clock[0] = NOW + timedelta(days=30)
    later = alice.patch(f"/recurring-rules/{rule['id']}", {"note": "next month"}).json()
    assert later["materialized"]["created"] == 4  # the window end moved 30 days
    dates = [o["expected_date"] for o in alice.occurrences(rule_id=rule["id"], limit=200)]
    assert len(dates) == len(set(dates)) == first_count + 4


def test_income_rule_with_certainty_and_yearly_leap_day(alice: User) -> None:
    account = alice.account()
    bonus = alice.category("Bonus", "INCOME")
    created = alice.rule(
        account,
        title="Annual bonus",
        rule_type="INCOME",
        certainty="ESTIMATED",
        category_id=bonus,
        cadence="YEARLY",
        anchor_date="2024-02-29",
    )
    assert created.status_code == 201, created.text
    rule = created.json()
    # Window [2026-02-12, 2027-03-22]: 2026-02-28 and 2027-02-28 (clamped from Feb 29).
    occurrences = alice.occurrences(rule_id=rule["id"])
    assert [o["expected_date"] for o in occurrences] == ["2026-02-28", "2027-02-28"]
    assert {(o["occurrence_type"], o["certainty"]) for o in occurrences} == {
        ("INCOME", "ESTIMATED")
    }


def test_rule_validation(alice: User, bob: User) -> None:
    account = alice.account()
    archived = alice.account("Old")
    assert alice.patch(f"/accounts/{archived}", {"is_archived": True}).status_code == 200
    salary = alice.category("Salary", "INCOME")
    bobs_account = bob.account()

    assert_error(alice.rule(account, rule_type="INCOME"), 422, "VALIDATION_ERROR")
    assert_error(alice.rule(account, certainty="CONFIRMED"), 422, "VALIDATION_ERROR")
    assert_error(alice.rule(account, cadence="DAILY"), 422, "VALIDATION_ERROR")
    assert_error(alice.rule(account, end_date="2026-01-30"), 422, "VALIDATION_ERROR")
    assert_error(alice.rule(account, amount_inr=25000.0), 422, "VALIDATION_ERROR")
    assert_error(alice.rule(account, category_id=salary), 422, "CATEGORY_KIND_MISMATCH")
    assert_error(alice.rule(archived), 409, "ACCOUNT_ARCHIVED")
    assert_error(alice.rule(bobs_account), 404, "NOT_FOUND")

    rule = alice.rule(account).json()["id"]
    assert_error(
        alice.patch(f"/recurring-rules/{rule}", {"rule_type": "INCOME"}), 422, "VALIDATION_ERROR"
    )
    assert_error(
        alice.patch(f"/recurring-rules/{rule}", {"certainty": "CONFIRMED"}), 422, "VALIDATION_ERROR"
    )
    assert_error(
        alice.patch(f"/recurring-rules/{rule}", {"end_date": "2025-01-01"}), 422, "VALIDATION_ERROR"
    )
    assert_error(alice.patch(f"/recurring-rules/{rule}", {"title": None}), 422, "VALIDATION_ERROR")
    assert_error(alice.patch(f"/recurring-rules/{rule}", {}), 422, "VALIDATION_ERROR")
    assert_error(
        alice.patch(f"/recurring-rules/{rule}", {"account_id": archived}), 409, "ACCOUNT_ARCHIVED"
    )
    assert_error(bob.patch(f"/recurring-rules/{rule}", {"note": "x"}), 404, "NOT_FOUND")
    assert_error(bob.get(f"/recurring-rules/{rule}"), 404, "NOT_FOUND")


def test_rule_update_follows_pending_and_never_touches_settled(alice: User) -> None:
    account = alice.account()
    rule = alice.rule(account).json()["id"]
    occurrences = alice.occurrences(rule_id=rule)
    overdue, march, april = occurrences[0], occurrences[1], occurrences[2]

    # Settle April early (manual) and skip May.
    settled = alice.post(
        f"/occurrences/{april['id']}/settle-manual",
        {"settled_date": "2026-03-15", "settled_amount_inr": "25000.00"},
    )
    assert settled.status_code == 200, settled.text
    assert alice.post(f"/occurrences/{occurrences[3]['id']}/skip").status_code == 200

    updated = alice.patch(
        f"/recurring-rules/{rule}", {"amount_inr": "26000.00", "title": "Rent v2"}
    )
    assert updated.status_code == 200, updated.text
    # Future PENDING rows (dated d0 or later) follow: 13 - overdue - settled - skipped = 10.
    assert updated.json()["materialized"] == {"created": 0, "updated": 10, "skipped": 0}

    by_id = {o["id"]: o for o in alice.occurrences(rule_id=rule)}
    assert by_id[march["id"]]["expected_amount_inr"] == "26000.00"
    assert by_id[march["id"]]["title"] == "Rent v2"
    # Overdue PENDING, settled and skipped rows keep their original values.
    assert by_id[overdue["id"]]["expected_amount_inr"] == "25000.00"
    assert by_id[april["id"]]["expected_amount_inr"] == "25000.00"
    assert by_id[april["id"]]["status"] == "SETTLED_MANUAL_NO_TXN"
    assert by_id[occurrences[3]["id"]]["title"] == "Rent"


def test_reschedule_and_deactivate_skip_future_pending_only(alice: User) -> None:
    account = alice.account()
    rule = alice.rule(account).json()["id"]
    overdue = alice.occurrences(rule_id=rule)[0]

    quarterly = alice.patch(f"/recurring-rules/{rule}", {"cadence": "QUARTERLY"}).json()
    # Quarterly from 2026-01-31 keeps 2026-04-30, 07-31, 10-31, 2027-01-31; 8 future rows drop.
    assert quarterly["materialized"] == {"created": 0, "updated": 0, "skipped": 8}
    pending = alice.occurrences(rule_id=rule, status="PENDING")
    assert [o["expected_date"] for o in pending] == [
        "2026-02-28",
        "2026-04-30",
        "2026-07-31",
        "2026-10-31",
        "2027-01-31",
    ]
    skipped = alice.occurrences(rule_id=rule, status="SKIPPED")
    assert {o["settlement_note"] for o in skipped} == {
        "Skipped automatically: no longer on the rule's schedule."
    }

    deactivated = alice.patch(f"/recurring-rules/{rule}", {"is_active": False})
    assert deactivated.status_code == 200
    assert deactivated.json()["materialized"] == {"created": 0, "updated": 0, "skipped": 4}
    pending = alice.occurrences(rule_id=rule, status="PENDING")
    assert [o["id"] for o in pending] == [overdue["id"]]  # overdue rows stay to be settled

    assert [r["id"] for r in alice.get("/recurring-rules").json()] == []
    listed = alice.get("/recurring-rules", params={"include_inactive": "true"}).json()
    assert [(r["id"], r["is_active"]) for r in listed] == [(rule, False)]


# --- occurrences, matching and settlement ------------------------------------------------------


def test_one_off_occurrence_and_listing_filters(alice: User, bob: User) -> None:
    a = alice.account("A")
    b = alice.account("B")
    expense = alice.one_off(a)
    assert expense.status_code == 201, expense.text
    assert expense.json()["rule_id"] is None
    income = alice.one_off(
        b,
        title="Freelance",
        occurrence_type="INCOME",
        certainty="CONFIRMED",
        expected_date="2026-04-10",
        expected_amount_inr="8000",
    ).json()

    assert len(alice.occurrences()) == 2
    assert [o["id"] for o in alice.occurrences(occurrence_type="INCOME")] == [income["id"]]
    assert [o["id"] for o in alice.occurrences(account_id=a)] == [expense.json()["id"]]
    assert [o["id"] for o in alice.occurrences(from_date="2026-04-01")] == [income["id"]]
    assert [o["id"] for o in alice.occurrences(to_date="2026-03-31")] == [expense.json()["id"]]
    assert len(alice.occurrences(status="PENDING")) == 2
    assert len(alice.get("/occurrences", params={"limit": 1}).json()) == 1
    assert_error(alice.get("/occurrences", params={"limit": 0}), 422, "VALIDATION_ERROR")
    assert_error(alice.get("/occurrences", params={"limit": 201}), 422, "VALIDATION_ERROR")
    assert_error(
        alice.get("/occurrences", params={"from_date": "2026-05-01", "to_date": "2026-04-01"}),
        422,
        "VALIDATION_ERROR",
    )
    assert bob.occurrences() == []
    assert_error(bob.get(f"/occurrences/{income['id']}"), 404, "NOT_FOUND")

    assert_error(alice.one_off(a, occurrence_type="INCOME"), 422, "VALIDATION_ERROR")
    assert_error(alice.one_off(a, certainty="ESTIMATED"), 422, "VALIDATION_ERROR")
    salary = alice.category("Salary", "INCOME")
    assert_error(alice.one_off(a, category_id=salary), 422, "CATEGORY_KIND_MISMATCH")


def test_match_candidates_are_scored_and_banded(alice: User) -> None:
    a = alice.account("A")
    b = alice.account("B")
    rent = alice.category("Rent")
    occurrence = alice.one_off(a, category_id=rent).json()["id"]

    high = alice.txn(a, category_id=rent, amount_inr="25000.00", merchant_or_title="Rent March")
    medium = alice.txn(
        a, amount_inr="25400.00", txn_date="2026-03-03", merchant_or_title="House rent"
    )
    low = alice.txn(b, amount_inr="24000.00", txn_date="2026-03-05", merchant_or_title="Landlord")
    alice.txn(a, amount_inr="30000.00", txn_date="2026-03-21", merchant_or_title="Other")  # 15
    alice.txn(a, txn_type="INCOME", amount_inr="25000.00", merchant_or_title="Rent")  # wrong type
    voided = alice.txn(a, amount_inr="25000.00", merchant_or_title="Rent")
    assert alice.post(f"/transactions/{voided}/void").status_code == 200
    alice.txn(a, amount_inr="25000.00", txn_date="2026-04-15", merchant_or_title="Rent")  # >31d
    c = alice.account("C")
    assert (
        alice.post(
            "/transfers",
            {
                "from_account_id": a,
                "to_account_id": c,
                "amount_inr": "25000.00",
                "transfer_date": "2026-03-01",
            },
        ).status_code
        == 201
    )

    response = alice.get(f"/occurrences/{occurrence}/match-candidates")
    assert response.status_code == 200, response.text
    candidates = response.json()
    summary = [(c["transaction"]["id"], c["score"], c["band"]) for c in candidates]
    assert summary == [(high, 100, "HIGH"), (medium, 78, "MEDIUM"), (low, 41, "LOW")]
    assert candidates[0]["breakdown"] == {
        "amount": 45,
        "date": 30,
        "account": 15,
        "category_title": 10,
    }
    assert candidates[1]["breakdown"] == {
        "amount": 35,
        "date": 24,
        "account": 15,
        "category_title": 4,
    }
    assert (candidates[1]["date_distance_days"], candidates[1]["amount_difference_inr"]) == (
        2,
        "400.00",
    )

    # A transaction that settles another occurrence is no longer a candidate.
    other = alice.one_off(a, expected_date="2026-03-02").json()["id"]
    assert (
        alice.post(
            f"/occurrences/{other}/settle-with-transaction", {"transaction_id": high}
        ).status_code
        == 200
    )
    remaining = [
        c["transaction"]["id"]
        for c in alice.get(f"/occurrences/{occurrence}/match-candidates").json()
    ]
    assert remaining == [medium, low]
    assert_error(alice.get(f"/occurrences/{other}/match-candidates"), 409, "OCCURRENCE_NOT_PENDING")


def test_settle_with_transaction(alice: User, bob: User, admin_conn: Connection) -> None:
    a = alice.account("A")
    b = alice.account("B")
    occurrence = alice.one_off(a).json()["id"]
    second = alice.one_off(a, expected_date="2026-03-02").json()["id"]
    txn = alice.txn(a, amount_inr="24990.00", txn_date="2026-03-02")

    income = alice.txn(a, txn_type="INCOME")
    refund = alice.txn(a, txn_type="REFUND")
    voided = alice.txn(a)
    assert alice.post(f"/transactions/{voided}/void").status_code == 200
    leg_transfer = alice.post(
        "/transfers",
        {
            "from_account_id": a,
            "to_account_id": b,
            "amount_inr": "10.00",
            "transfer_date": "2026-03-01",
        },
    ).json()
    leg = admin_rows(
        admin_conn,
        "SELECT id FROM app.transactions WHERE transfer_id = :t AND txn_type = 'TRANSFER_OUT'",
        t=leg_transfer["id"],
    )[0].id
    bobs = bob.txn(bob.account())

    path = f"/occurrences/{occurrence}/settle-with-transaction"
    assert_error(alice.post(path, {"transaction_id": income}), 422, "TRANSACTION_TYPE_MISMATCH")
    assert_error(alice.post(path, {"transaction_id": refund}), 422, "TRANSACTION_TYPE_MISMATCH")
    assert_error(alice.post(path, {"transaction_id": str(leg)}), 422, "TRANSACTION_TYPE_MISMATCH")
    assert_error(alice.post(path, {"transaction_id": voided}), 409, "TRANSACTION_VOIDED")
    assert_error(alice.post(path, {"transaction_id": bobs}), 404, "NOT_FOUND")
    assert_error(alice.post(path, {"transaction_id": "nope"}), 422, "VALIDATION_ERROR")
    assert_error(bob.post(path, {"transaction_id": bobs}), 404, "NOT_FOUND")

    settled = alice.post(path, {"transaction_id": txn})
    assert settled.status_code == 200, settled.text
    body = settled.json()
    assert body["status"] == "SETTLED_WITH_TXN"
    assert (body["matched_transaction_id"], body["settled_date"], body["settled_amount_inr"]) == (
        txn,
        "2026-03-02",
        "24990.00",
    )
    assert body["settled_at"].endswith("Z")
    assert (body["settlement_timezone"], body["is_overdue"]) == (None, False)

    # Double match: the same occurrence again, or the same transaction elsewhere.
    assert_error(alice.post(path, {"transaction_id": txn}), 409, "OCCURRENCE_NOT_PENDING")
    assert_error(
        alice.post(f"/occurrences/{second}/settle-with-transaction", {"transaction_id": txn}),
        409,
        "TRANSACTION_ALREADY_MATCHED",
    )
    assert_error(alice.post(f"/occurrences/{occurrence}/skip"), 409, "OCCURRENCE_NOT_PENDING")


def test_settle_manual_uses_profile_timezone(alice: User, pinned_clock: list[datetime]) -> None:
    account = alice.account()
    first = alice.one_off(account).json()["id"]
    second = alice.one_off(account, expected_date="2026-03-16").json()["id"]

    # 2026-03-15 20:00 UTC: already 2026-03-16 in Kolkata, still 2026-03-15 in New York.
    pinned_clock[0] = datetime(2026, 3, 15, 20, 0, tzinfo=UTC)
    body = {
        "settled_date": "2026-03-16",
        "settled_amount_inr": "25000",
        "settlement_note": " cash ",
    }

    kolkata = alice.post(f"/occurrences/{first}/settle-manual", body)
    assert kolkata.status_code == 200, kolkata.text
    settled = kolkata.json()
    assert settled["status"] == "SETTLED_MANUAL_NO_TXN"
    assert (settled["settled_date"], settled["settled_amount_inr"]) == ("2026-03-16", "25000.00")
    assert (settled["settlement_timezone"], settled["settlement_note"]) == ("Asia/Kolkata", "cash")
    assert settled["matched_transaction_id"] is None
    assert_error(
        alice.post(f"/occurrences/{first}/settle-manual", body), 409, "OCCURRENCE_NOT_PENDING"
    )

    assert alice.patch("/me", {"timezone": "America/New_York"}).status_code == 200
    assert_error(
        alice.post(f"/occurrences/{second}/settle-manual", body), 422, "SETTLEMENT_DATE_IN_FUTURE"
    )
    ok = alice.post(f"/occurrences/{second}/settle-manual", body | {"settled_date": "2026-03-15"})
    assert ok.status_code == 200, ok.text
    assert ok.json()["settlement_timezone"] == "America/New_York"


def test_settle_manual_validation(alice: User) -> None:
    occurrence = alice.one_off(alice.account()).json()["id"]
    path = f"/occurrences/{occurrence}/settle-manual"
    base = {"settled_date": "2026-03-01", "settled_amount_inr": "10.00"}
    for override in (
        {"settled_amount_inr": "0"},
        {"settled_amount_inr": "-1.00"},
        {"settled_amount_inr": 10.0},
        {"settled_date": "1999-12-31"},
        {"settlement_timezone": "UTC"},  # server-captured only
        {"settlement_note": "x" * 281},
    ):
        assert_error(alice.post(path, base | override), 422, "VALIDATION_ERROR")
    assert_error(alice.post(path, {"settled_amount_inr": "10.00"}), 422, "VALIDATION_ERROR")
    assert alice.get(f"/occurrences/{occurrence}").json()["status"] == "PENDING"


def test_skip(alice: User, bob: User) -> None:
    occurrence = alice.one_off(alice.account()).json()["id"]
    assert_error(bob.post(f"/occurrences/{occurrence}/skip"), 404, "NOT_FOUND")
    skipped = alice.post(f"/occurrences/{occurrence}/skip", {"settlement_note": "holiday"})
    assert skipped.status_code == 200, skipped.text
    body = skipped.json()
    assert (body["status"], body["settlement_note"], body["settled_at"]) == (
        "SKIPPED",
        "holiday",
        None,
    )
    assert body["is_overdue"] is False
    assert_error(alice.post(f"/occurrences/{occurrence}/skip"), 409, "OCCURRENCE_NOT_PENDING")
    assert_error(
        alice.post(
            f"/occurrences/{occurrence}/settle-manual",
            {"settled_date": "2026-03-01", "settled_amount_inr": "1.00"},
        ),
        409,
        "OCCURRENCE_NOT_PENDING",
    )


# --- isolation and lockout ---------------------------------------------------------------------


def test_cross_user_ids_are_not_found(alice: User, bob: User) -> None:
    account = alice.account()
    food = alice.category("Food")
    rule = alice.rule(account).json()["id"]
    occurrence = alice.occurrences(rule_id=rule)[1]["id"]
    budget = alice.put(f"/budgets/{food}/2026-03", {"limit_inr": "10.00"}).json()["id"]
    bobs_account = bob.account()

    for method, path, body in (
        ("PUT", f"/budgets/{food}/2026-03", {"limit_inr": "1.00"}),
        ("DELETE", f"/budgets/{budget}", None),
        ("GET", f"/recurring-rules/{rule}", None),
        ("PATCH", f"/recurring-rules/{rule}", {"note": "x"}),
        ("GET", f"/occurrences/{occurrence}", None),
        ("GET", f"/occurrences/{occurrence}/match-candidates", None),
        ("POST", f"/occurrences/{occurrence}/skip", None),
        (
            "POST",
            f"/occurrences/{occurrence}/settle-manual",
            {"settled_date": "2026-03-01", "settled_amount_inr": "1.00"},
        ),
        (
            "POST",
            f"/occurrences/{occurrence}/settle-with-transaction",
            {"transaction_id": bob.txn(bobs_account)},
        ),
    ):
        assert_error(bob.request(method, path, body), 404, "NOT_FOUND")
    assert bob.get("/budgets", params={"month": "2026-03"}).json() == []
    assert bob.get("/recurring-rules", params={"include_inactive": "true"}).json() == []
    assert alice.get(f"/occurrences/{occurrence}").json()["status"] == "PENDING"


def test_routes_need_a_token(client: TestClient) -> None:
    some = str(uuid.uuid4())
    for method, path in (
        ("GET", "/api/v1/budgets?month=2026-03"),
        ("PUT", f"/api/v1/budgets/{some}/2026-03"),
        ("DELETE", f"/api/v1/budgets/{some}"),
        ("GET", "/api/v1/recurring-rules"),
        ("POST", "/api/v1/recurring-rules"),
        ("PATCH", f"/api/v1/recurring-rules/{some}"),
        ("GET", "/api/v1/occurrences"),
        ("POST", "/api/v1/occurrences"),
        ("GET", f"/api/v1/occurrences/{some}/match-candidates"),
        ("POST", f"/api/v1/occurrences/{some}/settle-with-transaction"),
        ("POST", f"/api/v1/occurrences/{some}/settle-manual"),
        ("POST", f"/api/v1/occurrences/{some}/skip"),
    ):
        assert client.request(method, path).status_code == 401, (method, path)


def test_deletion_lockout_blocks_every_m5_route(alice: User, admin_conn: Connection) -> None:
    account = alice.account()
    food = alice.category("Food")
    budget = alice.put(f"/budgets/{food}/2026-03", {"limit_inr": "10.00"}).json()["id"]
    rule = alice.rule(account).json()["id"]
    occurrence = alice.occurrences(rule_id=rule)[1]["id"]
    txn = alice.txn(account)

    admin_conn.rollback()
    admin_conn.execute(
        text("UPDATE app.user_profiles SET deletion_requested_at = now() WHERE user_id = :u"),
        {"u": alice.id},
    )
    admin_conn.commit()

    calls: list[tuple[str, str, Any]] = [
        ("GET", "/budgets?month=2026-03", None),
        ("PUT", f"/budgets/{food}/2026-04", {"limit_inr": "1.00"}),
        ("DELETE", f"/budgets/{budget}", None),
        ("GET", "/recurring-rules", None),
        (
            "POST",
            "/recurring-rules",
            {
                "account_id": account,
                "title": "x",
                "rule_type": "EXPENSE",
                "amount_inr": "1.00",
                "cadence": "WEEKLY",
                "anchor_date": "2026-03-01",
            },
        ),
        ("GET", f"/recurring-rules/{rule}", None),
        ("PATCH", f"/recurring-rules/{rule}", {"is_active": False}),
        ("GET", "/occurrences", None),
        (
            "POST",
            "/occurrences",
            {
                "account_id": account,
                "title": "x",
                "occurrence_type": "EXPENSE",
                "expected_date": "2026-03-01",
                "expected_amount_inr": "1.00",
            },
        ),
        ("GET", f"/occurrences/{occurrence}", None),
        ("GET", f"/occurrences/{occurrence}/match-candidates", None),
        ("POST", f"/occurrences/{occurrence}/settle-with-transaction", {"transaction_id": txn}),
        (
            "POST",
            f"/occurrences/{occurrence}/settle-manual",
            {"settled_date": "2026-03-01", "settled_amount_inr": "1.00"},
        ),
        ("POST", f"/occurrences/{occurrence}/skip", None),
    ]
    for method, path, body in calls:
        assert_error(alice.request(method, path, body), 403, "ACCOUNT_DELETION_IN_PROGRESS")

    statuses = admin_rows(
        admin_conn,
        "SELECT DISTINCT status FROM app.scheduled_occurrences WHERE user_id = :u",
        u=alice.id,
    )
    assert [r.status for r in statuses] == ["PENDING"]
    assert (
        len(admin_rows(admin_conn, "SELECT id FROM app.budgets WHERE user_id = :u", u=alice.id))
        == 1
    )
    rules = admin_rows(
        admin_conn, "SELECT is_active FROM app.recurring_rules WHERE user_id = :u", u=alice.id
    )
    assert [r.is_active for r in rules] == [True]
