"""``GET /api/v1/alerts`` end to end on PostgreSQL 16 (Milestone 9).

JWT -> fde_api_role -> SET LOCAL ROLE fde_rls_user -> RLS. The service clock is
pinned: 2026-03-15 06:00 UTC, so ``d0`` = 2026-03-15 in Asia/Kolkata (day 15 of
31) and the default 30-day horizon ends on 14 Apr (lookahead 15-21 Apr). Every
expected amount is worked out by hand in the comments.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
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

NOW = datetime(2026, 3, 15, 6, 0, tzinfo=UTC)
MONEY = re.compile(r"^-?\d+\.\d{2}$")
ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MONTH = re.compile(r"^\d{4}-\d{2}$")

# Every application table, to prove that reading alerts writes nothing.
APP_TABLES = (
    "user_profiles",
    "accounts",
    "categories",
    "balance_snapshots",
    "transactions",
    "transfers",
    "snapshot_transaction_decisions",
    "budgets",
    "recurring_rules",
    "scheduled_occurrences",
    "savings_goals",
    "planned_savings_allocations",
    "csv_import_batches",
    "csv_import_rows",
    "purchase_scenarios",
)
CATEGORIES = (
    "SHORTFALL",
    "BUFFER_BREACH",
    "HORIZON_CLIFF",
    "ACCOUNT_SHORTFALL",
    "SAME_DAY_COLLISION",
    "STALE_SNAPSHOT",
    "OVERDUE_BILL",
    "OVERDUE_INCOME",
    "POTENTIAL_DOUBLE_COUNT",
    "BUDGET_PACE",
)


@pytest.fixture(scope="module")
def key() -> SigningKey:
    return rsa_signing_key("it-m9-alerts")


@pytest.fixture(autouse=True)
def pinned_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clock, "utcnow", lambda: NOW)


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

    def ok(self, method: str, path: str, body: Any = None, status: int = 200) -> Any:
        response = self.request(method, path, body)
        assert response.status_code == status, response.text
        return response.json()

    def alerts(self, **params: Any) -> Any:
        response = self.request("GET", "/alerts", params=params)
        assert response.status_code == 200, response.text
        return response.json()

    def account(self, name: str, account_type: str = "BANK_SAVINGS") -> str:
        body = {"name": name, "account_type": account_type}
        return str(self.ok("POST", "/accounts", body, 201)["id"])

    def snapshot(self, account_id: str, balance: str, mode: str, on: str, **extra: Any) -> str:
        body = {"balance_inr": balance, "boundary_mode": mode, "snapshot_date": on, **extra}
        return str(self.ok("POST", f"/accounts/{account_id}/snapshots", body, 201)["id"])

    def txn(self, account_id: str, amount: str, on: str, **extra: Any) -> str:
        body: dict[str, Any] = {
            "account_id": account_id,
            "txn_type": "EXPENSE",
            "amount_inr": amount,
            "txn_date": on,
            "merchant_or_title": "Shop",
            **extra,
        }
        return str(self.ok("POST", "/transactions", body, 201)["id"])

    def occurrence(
        self, account_id: str, title: str, kind: str, on: str, amount: str, **extra: Any
    ) -> str:
        body = {
            "account_id": account_id,
            "title": title,
            "occurrence_type": kind,
            "expected_date": on,
            "expected_amount_inr": amount,
            **extra,
        }
        return str(self.ok("POST", "/occurrences", body, 201)["id"])

    def category(self, name: str) -> str:
        return str(self.ok("POST", "/categories", {"name": name, "kind": "EXPENSE"}, 201)["id"])

    def budget(self, category_id: str, month: str, limit: str) -> None:
        self.ok("PUT", f"/budgets/{category_id}/{month}", {"limit_inr": limit})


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


def facts(alert: dict[str, Any]) -> dict[str, Any]:
    return {item["key"]: item["value"] for item in alert["evidence"]}


def by_key(body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {alert["alert_key"]: alert for alert in body["alerts"]}


def table_fingerprints(admin_conn: Connection) -> dict[str, tuple[int, str]]:
    admin_conn.rollback()
    result: dict[str, tuple[int, str]] = {}
    for table in APP_TABLES:
        digest_sql = "md5(coalesce(string_agg(t::text, '|' ORDER BY t::text), ''))"
        statement = f"SELECT count(*), {digest_sql} FROM app.{table} t"  # noqa: S608
        count, digest = admin_conn.execute(text(statement)).one()
        result[table] = (count, digest)
    admin_conn.rollback()
    return result


# --- Seeds ------------------------------------------------------------------------------------


def seed_cash_alerts(user: User, salary_certainty: str = "CONFIRMED") -> dict[str, str]:
    """SHORTFALL, two ACCOUNT_SHORTFALLs, a SAME_DAY_COLLISION and a HORIZON_CLIFF.

    Buffer 1,000.00. Main 20,000.00 + Pocket 100.00 = 20,100.00 today.
    17 Mar: Insurance 25,000.00 out before Salary 30,000.00 in -> trough -4,900.00
    (Main alone -5,000.00), close 25,100.00. 18 Mar: Pocket 600.00 -> Pocket -500.00,
    total 24,500.00. 16 Apr (lookahead): Tax 40,000.00 -> -15,500.00.
    """
    user.ok("PATCH", "/me", {"safety_buffer_inr": "1000.00"})
    hdfc = user.account("Main")
    wallet = user.account("Pocket", "WALLET")
    user.snapshot(hdfc, "20000.00", "START_OF_DAY", "2026-03-15")
    user.snapshot(wallet, "100.00", "START_OF_DAY", "2026-03-15")
    user.occurrence(hdfc, "Insurance", "EXPENSE", "2026-03-17", "25000.00")
    user.occurrence(hdfc, "Salary", "INCOME", "2026-03-17", "30000.00", certainty=salary_certainty)
    user.occurrence(wallet, "Wallet top-up fee", "EXPENSE", "2026-03-18", "600.00")
    user.occurrence(hdfc, "Tax", "EXPENSE", "2026-04-16", "40000.00")
    return {"hdfc": hdfc, "wallet": wallet}


def seed_data_quality(user: User) -> dict[str, str]:
    """STALE_SNAPSHOT x3, OVERDUE_BILL x2, OVERDUE_INCOME and both POTENTIAL_DOUBLE_COUNTs."""
    hdfc = user.account("HDFC")
    wallet = user.account("Wallet", "WALLET")  # no snapshot
    stale = user.account("Stale")
    ancient = user.account("Ancient")
    savings = user.account("Savings")
    utilities = user.category("Utilities")

    user.snapshot(hdfc, "50000.00", "START_OF_DAY", "2026-03-15")
    # START_OF_DAY 1 Mar = 28 Feb 18:30 UTC: 14 days 11.5 hours old -> WARNING.
    user.snapshot(stale, "1000.00", "START_OF_DAY", "2026-03-01")
    # START_OF_DAY 1 Feb = 31 Jan 18:30 UTC: 42 days old -> CRITICAL.
    ancient_snapshot = user.snapshot(ancient, "1000.00", "START_OF_DAY", "2026-02-01")
    savings_snapshot = user.snapshot(
        savings, "1000.00", "AS_OF_TIMESTAMP", "2026-03-12", snapshot_time_at="2026-03-12T06:30:00Z"
    )
    coffee = user.txn(savings, "50.00", "2026-03-12", merchant_or_title="Coffee")  # untimed

    electricity = user.occurrence(hdfc, "Electricity", "EXPENSE", "2026-02-01", "1500.00")
    phone = user.occurrence(hdfc, "Phone", "EXPENSE", "2026-03-10", "499.00")
    freelance = user.occurrence(
        hdfc, "Freelance", "INCOME", "2026-03-05", "3000.00", certainty="CONFIRMED"
    )
    internet = user.occurrence(
        hdfc, "Internet bill", "EXPENSE", "2026-03-18", "999.00", category_id=utilities
    )
    # Paid on 14 Mar but never linked: exact 45 + 4 days 16 + account 15 + category 6 +
    # title 4 = 86 >= 70.
    paid = user.txn(
        hdfc, "999.00", "2026-03-14", merchant_or_title="Internet", category_id=utilities
    )
    return {
        "hdfc": hdfc,
        "wallet": wallet,
        "stale": stale,
        "ancient": ancient,
        "ancient_snapshot": ancient_snapshot,
        "savings": savings,
        "savings_snapshot": savings_snapshot,
        "coffee": coffee,
        "electricity": electricity,
        "phone": phone,
        "freelance": freelance,
        "internet": internet,
        "paid": paid,
    }


# --- Categories end to end --------------------------------------------------------------------


def test_cash_alerts_end_to_end(alice: User) -> None:
    ids = seed_cash_alerts(alice)
    body = alice.alerts()

    assert body["as_of"] == "2026-03-15T06:00:00Z"
    assert (body["d0"], body["timezone"]) == ("2026-03-15", "Asia/Kolkata")
    assert (body["horizon_days"], body["horizon_end_date"]) == (30, "2026-04-14")
    assert (body["income_certainty"], body["includes_estimated_income"]) == (
        "CONFIRMED_ONLY",
        False,
    )
    assert body["safety_buffer_inr"] == "1000.00"
    assert (body["severity_filter"], body["category_filter"]) == (None, None)
    assert [(a["severity"], a["alert_key"]) for a in body["alerts"]] == [
        ("CRITICAL", "SHORTFALL:aggregate"),
        ("CRITICAL", f"ACCOUNT_SHORTFALL:{ids['hdfc']}"),
        ("CRITICAL", f"ACCOUNT_SHORTFALL:{ids['wallet']}"),
        ("WARNING", "HORIZON_CLIFF:aggregate"),
        ("WARNING", "SAME_DAY_COLLISION:2026-03-17"),
    ]
    assert body["summary"] == {
        "total_count": 5,
        "critical_count": 3,
        "warning_count": 2,
        "info_count": 0,
        "by_category": {
            "SHORTFALL": 1,
            "BUFFER_BREACH": 0,
            "HORIZON_CLIFF": 1,
            "ACCOUNT_SHORTFALL": 2,
            "SAME_DAY_COLLISION": 1,
            "STALE_SNAPSHOT": 0,
            "OVERDUE_BILL": 0,
            "OVERDUE_INCOME": 0,
            "POTENTIAL_DOUBLE_COUNT": 0,
            "BUDGET_PACE": 0,
        },
    }
    assert body["filtered_count"] == 5

    alerts = by_key(body)
    shortfall = alerts["SHORTFALL:aggregate"]
    assert shortfall["category"] == "SHORTFALL"
    assert shortfall["title"] == "Cash shortfall projected"
    assert shortfall["explanation"] == (
        "Liquid cash across your active accounts is projected to fall to -₹4,900.00 on "
        "17 Mar 2026, within the next 30 days. Unencumbered cash bottoms out at -₹4,900.00 "
        "against your ₹1,000.00 safety buffer."
    )
    assert (shortfall["relevant_date"], shortfall["amount_inr"]) == ("2026-03-17", "4900.00")
    assert shortfall["evidence"][0] == {
        "key": "min_liquid_balance_inr",
        "kind": "INR",
        "value": "-4900.00",
    }
    assert facts(shortfall) == {
        "min_liquid_balance_inr": "-4900.00",
        "min_liquid_date": "2026-03-17",
        "shortfall_inr": "4900.00",
        "min_unencumbered_balance_inr": "-4900.00",
        "binding_trough_date": "2026-03-17",
        "safety_buffer_inr": "1000.00",
        "binding_driver_1_title": "Insurance",
        "binding_driver_1_amount_inr": "25000.00",
    }

    hdfc = facts(alerts[f"ACCOUNT_SHORTFALL:{ids['hdfc']}"])
    assert (hdfc["account_name"], hdfc["min_projected_liquid_balance_inr"]) == (
        "Main",
        "-5000.00",
    )
    wallet = alerts[f"ACCOUNT_SHORTFALL:{ids['wallet']}"]
    assert wallet["title"] == "Pocket projected below ₹0.00"
    assert facts(wallet)["account_id"] == ids["wallet"]
    assert (facts(wallet)["min_balance_date"], wallet["amount_inr"]) == ("2026-03-18", "500.00")

    # STS is 0.00 (the horizon trough is already below the buffer); the lookahead trough
    # -15,500.00 is deeper: 1,000.00 - (-15,500.00) = 16,500.00 below the buffer.
    cliff = alerts["HORIZON_CLIFF:aggregate"]
    assert cliff["title"] == "Cash dip just past your 30-day horizon"
    assert cliff["explanation"] == (
        "Unencumbered cash is projected to drop to -₹15,500.00 on 16 Apr 2026, just after "
        "your 30-day horizon ends. That is lower than any day within the horizon and "
        "₹16,500.00 below your ₹1,000.00 safety buffer."
    )
    assert facts(cliff)["cliff_safe_sts_inr"] == "0.00"
    assert facts(cliff)["lookahead_start_date"] == "2026-04-15"

    collision = alerts["SAME_DAY_COLLISION:2026-03-17"]
    assert facts(collision) == {
        "date": "2026-03-17",
        "outflows_inr": "25000.00",
        "inflows_inr": "30000.00",
        "trough_unencumbered_inr": "-4900.00",
        "closing_unencumbered_inr": "25100.00",
        "safety_buffer_inr": "1000.00",
        "shortfall_below_buffer_inr": "5900.00",
    }


def test_estimated_income_only_counts_when_asked(alice: User) -> None:
    seed_cash_alerts(alice, salary_certainty="ESTIMATED")
    confirmed = alice.alerts()
    # Without the salary: 20,100.00 - 25,000.00 = -4,900.00 on 17 Mar, then -5,500.00 on 18 Mar.
    assert confirmed["summary"]["by_category"]["SAME_DAY_COLLISION"] == 0
    assert facts(by_key(confirmed)["SHORTFALL:aggregate"])["min_liquid_balance_inr"] == "-5500.00"
    estimated = alice.alerts(income_certainty="INCLUDE_ESTIMATED")
    assert estimated["includes_estimated_income"] is True
    assert estimated["summary"]["by_category"]["SAME_DAY_COLLISION"] == 1
    assert facts(by_key(estimated)["SHORTFALL:aggregate"])["min_liquid_balance_inr"] == "-4900.00"


def test_buffer_breach_without_a_cash_shortfall(alice: User) -> None:
    alice.ok("PATCH", "/me", {"safety_buffer_inr": "1000.00"})
    hdfc = alice.account("HDFC")
    alice.snapshot(hdfc, "5000.00", "START_OF_DAY", "2026-03-15")
    alice.occurrence(hdfc, "Rent", "EXPENSE", "2026-03-20", "4500.00")  # 5,000 - 4,500 = 500
    body = alice.alerts()
    assert [a["alert_key"] for a in body["alerts"]] == ["BUFFER_BREACH:aggregate"]
    alert = body["alerts"][0]
    assert (alert["severity"], alert["amount_inr"], alert["relevant_date"]) == (
        "WARNING",
        "500.00",
        "2026-03-20",
    )
    assert facts(alert)["shortfall_below_buffer_inr"] == "500.00"
    assert facts(alert)["min_liquid_balance_inr"] == "500.00"


def test_data_quality_alerts_end_to_end(alice: User) -> None:
    ids = seed_data_quality(alice)
    body = alice.alerts()
    assert [(a["severity"], a["alert_key"]) for a in body["alerts"]] == [
        ("CRITICAL", f"STALE_SNAPSHOT:{ids['ancient']}"),
        ("CRITICAL", f"OVERDUE_BILL:{ids['electricity']}"),
        ("WARNING", f"STALE_SNAPSHOT:{ids['stale']}"),  # dated 1 Mar
        ("WARNING", f"STALE_SNAPSHOT:{ids['wallet']}"),  # no date: last
        ("WARNING", f"OVERDUE_BILL:{ids['phone']}"),
        ("WARNING", f"POTENTIAL_DOUBLE_COUNT:transaction:{ids['coffee']}"),  # 12 Mar
        ("WARNING", f"POTENTIAL_DOUBLE_COUNT:occurrence:{ids['internet']}"),  # 18 Mar
        ("INFO", f"OVERDUE_INCOME:{ids['freelance']}"),
    ]
    summary = body["summary"]
    assert (summary["total_count"], summary["critical_count"]) == (8, 2)
    assert (summary["warning_count"], summary["info_count"]) == (5, 1)

    alerts = by_key(body)
    ancient = alerts[f"STALE_SNAPSHOT:{ids['ancient']}"]
    assert ancient["title"] == "Balance for Ancient is 42 days old"
    assert ancient["relevant_date"] == "2026-02-01"
    assert ancient["amount_inr"] is None
    assert facts(ancient) == {
        "account_id": ids["ancient"],
        "account_name": "Ancient",
        "freshness_status": "CRITICAL",
        "missing_snapshot": False,
        "snapshot_age_days": 42,
        "anchor_snapshot_id": ids["ancient_snapshot"],
        "snapshot_date": "2026-02-01",
    }
    assert facts(alerts[f"STALE_SNAPSHOT:{ids['stale']}"])["snapshot_age_days"] == 14
    wallet = facts(alerts[f"STALE_SNAPSHOT:{ids['wallet']}"])
    assert (wallet["missing_snapshot"], wallet["snapshot_age_days"]) == (True, None)
    assert (wallet["freshness_status"], wallet["snapshot_date"]) == ("MISSING", None)

    electricity = alerts[f"OVERDUE_BILL:{ids['electricity']}"]
    assert electricity["explanation"] == (
        "Electricity for ₹1,500.00 was expected on 1 Feb 2026 and is 42 days overdue. The "
        "projection counts it as due today until it is settled or skipped."
    )
    assert facts(electricity)["days_overdue"] == 42
    assert facts(alerts[f"OVERDUE_BILL:{ids['phone']}"])["days_overdue"] == 5
    freelance = alerts[f"OVERDUE_INCOME:{ids['freelance']}"]
    assert freelance["title"] == "Income not received: Freelance"
    assert facts(freelance)["expected_amount_inr"] == "3000.00"

    coffee = facts(alerts[f"POTENTIAL_DOUBLE_COUNT:transaction:{ids['coffee']}"])
    assert coffee == {
        "reason": "AMBIGUOUS_SAME_DAY_TXN",
        "account_id": ids["savings"],
        "account_name": "Savings",
        "transaction_id": ids["coffee"],
        "transaction_title": "Coffee",
        "snapshot_id": ids["savings_snapshot"],
        "txn_date": "2026-03-12",
        "amount_inr": "50.00",
    }
    internet = alerts[f"POTENTIAL_DOUBLE_COUNT:occurrence:{ids['internet']}"]
    assert internet["explanation"] == (
        "Pending Internet bill for ₹999.00 on 18 Mar 2026 matches Internet for ₹999.00 on "
        "14 Mar 2026, a transaction no occurrence is linked to (match score 86 of 100). If "
        "they are the same payment, the projection counts it twice."
    )
    assert facts(internet) == {
        "reason": "LIKELY_DUPLICATE_OCCURRENCE",
        "occurrence_id": ids["internet"],
        "transaction_id": ids["paid"],
        "account_id": ids["hdfc"],
        "occurrence_title": "Internet bill",
        "transaction_title": "Internet",
        "match_score": 86,
        "expected_date": "2026-03-18",
        "txn_date": "2026-03-14",
        "expected_amount_inr": "999.00",
        "txn_amount_inr": "999.00",
    }


def test_settling_and_skipping_clear_their_alerts(alice: User) -> None:
    ids = seed_data_quality(alice)
    alice.ok(
        "POST",
        f"/occurrences/{ids['internet']}/settle-with-transaction",
        {"transaction_id": ids["paid"]},
    )
    alice.ok("POST", f"/occurrences/{ids['phone']}/skip", {})
    alice.ok(
        "POST",
        f"/occurrences/{ids['electricity']}/settle-manual",
        {"settled_date": "2026-03-14", "settled_amount_inr": "1500.00"},
    )
    keys = set(by_key(alice.alerts()))
    assert f"POTENTIAL_DOUBLE_COUNT:occurrence:{ids['internet']}" not in keys
    assert f"OVERDUE_BILL:{ids['phone']}" not in keys
    assert f"OVERDUE_BILL:{ids['electricity']}" not in keys
    assert f"POTENTIAL_DOUBLE_COUNT:transaction:{ids['coffee']}" in keys
    assert f"OVERDUE_INCOME:{ids['freelance']}" in keys


def test_a_transaction_linked_to_another_occurrence_is_not_a_duplicate(alice: User) -> None:
    hdfc = alice.account("HDFC")
    alice.snapshot(hdfc, "50000.00", "START_OF_DAY", "2026-03-15")
    first = alice.occurrence(hdfc, "Gym", "EXPENSE", "2026-03-14", "800.00")
    paid = alice.txn(hdfc, "800.00", "2026-03-14", merchant_or_title="Gym")
    alice.ok("POST", f"/occurrences/{first}/settle-with-transaction", {"transaction_id": paid})
    # Next week's Gym: exact 45 + 6 days 8 + account 15 + title 4 = 72, but the only
    # candidate is already linked to the first occurrence.
    alice.occurrence(hdfc, "Gym", "EXPENSE", "2026-03-20", "800.00")
    assert alice.alerts()["alerts"] == []


def test_budget_pace_end_to_end(alice: User) -> None:
    hdfc = alice.account("HDFC")
    alice.snapshot(hdfc, "90000.00", "START_OF_DAY", "2026-03-15")
    food, travel, fuel = alice.category("Food"), alice.category("Travel"), alice.category("Fuel")
    alice.budget(food, "2026-03", "1000.00")
    alice.budget(travel, "2026-03", "2000.00")
    alice.budget(fuel, "2026-03", "3000.00")
    alice.budget(food, "2026-04", "1.00")  # another month: ignored
    # Food: 900.00 + 200.00 (PENDING) - 50.00 (REFUND) = 1,050.00 >= 1,000.00 -> CRITICAL.
    alice.txn(hdfc, "900.00", "2026-03-02", category_id=food)
    alice.txn(hdfc, "200.00", "2026-03-03", category_id=food, status="PENDING")
    alice.txn(hdfc, "50.00", "2026-03-04", category_id=food, txn_type="REFUND")
    voided = alice.txn(hdfc, "5000.00", "2026-03-05", category_id=food)
    alice.ok("POST", f"/transactions/{voided}/void", {"void_reason": "typo"})
    alice.txn(hdfc, "700.00", "2026-02-28", category_id=food)  # last month
    # Travel: 1,000.00 = 50.00%, and 1,000.00 x 31 = 31,000 > 2,000.00 x 15 = 30,000 -> WARNING.
    alice.txn(hdfc, "1000.00", "2026-03-10", category_id=travel)
    # Fuel: 1,200.00 = 40.00% so far; the 2,000.00 dated 20 Mar is not spent yet.
    alice.txn(hdfc, "1200.00", "2026-03-11", category_id=fuel)
    alice.txn(hdfc, "2000.00", "2026-03-20", category_id=fuel)

    body = alice.alerts()
    assert [(a["severity"], a["title"]) for a in body["alerts"]] == [
        ("CRITICAL", "Food budget exceeded"),
        ("WARNING", "Travel spending ahead of pace"),
    ]
    food_alert, travel_alert = body["alerts"]
    assert food_alert["explanation"] == (
        "You have spent ₹1,050.00 of your ₹1,000.00 Food budget for March 2026 (105.00%) as of "
        "day 15 of 31. That is ₹50.00 over."
    )
    assert (food_alert["relevant_date"], food_alert["amount_inr"]) == (None, "1050.00")
    evidence = facts(travel_alert)
    assert evidence == {
        "budget_id": evidence["budget_id"],
        "category_id": travel,
        "category_name": "Travel",
        "month": "2026-03",
        "limit_inr": "2000.00",
        "spent_inr": "1000.00",
        "remaining_inr": "1000.00",
        "spent_pct": "50.00",
        "projected_month_end_inr": "2066.67",  # 1,000.00 x 31 / 15 = 2,066.666...
        "day_of_month": 15,
        "days_in_month": 31,
    }
    kinds = {item["key"]: item["kind"] for item in travel_alert["evidence"]}
    assert (kinds["month"], kinds["spent_pct"], kinds["budget_id"]) == ("MONTH", "PERCENT", "ID")
    # Food's spend matches the Budgets screen (same M5 rule, nothing dated after d0).
    listed = {b["category_id"]: b for b in alice.ok("GET", "/budgets?month=2026-03")}
    assert listed[food]["spent_inr"] == "1050.00"
    assert listed[fuel]["spent_inr"] == "3200.00"  # the Budgets screen counts the whole month


# --- Filters, parameters and validation -------------------------------------------------------


def test_filters_narrow_the_list_but_not_the_summary(alice: User) -> None:
    seed_data_quality(alice)
    everything = alice.alerts()
    critical = alice.alerts(severity="CRITICAL")
    assert critical["summary"] == everything["summary"]
    assert critical["severity_filter"] == "CRITICAL"
    assert critical["filtered_count"] == len(critical["alerts"]) == 2
    assert {a["severity"] for a in critical["alerts"]} == {"CRITICAL"}

    stale = alice.alerts(category="STALE_SNAPSHOT")
    assert (stale["category_filter"], stale["filtered_count"]) == ("STALE_SNAPSHOT", 3)
    both = alice.alerts(severity="WARNING", category="STALE_SNAPSHOT")
    assert [a["alert_key"] for a in both["alerts"]] == [
        a["alert_key"]
        for a in everything["alerts"]
        if a["severity"] == "WARNING" and a["category"] == "STALE_SNAPSHOT"
    ]
    assert both["filtered_count"] == 2
    none = alice.alerts(category="BUDGET_PACE")
    assert (none["alerts"], none["filtered_count"]) == ([], 0)
    assert none["summary"]["total_count"] == 8


def test_profile_defaults_apply_and_query_parameters_win(alice: User) -> None:
    alice.ok(
        "PATCH",
        "/me",
        {"default_horizon_days": 60, "default_income_certainty": "INCLUDE_ESTIMATED"},
    )
    body = alice.alerts()
    assert (body["horizon_days"], body["horizon_end_date"]) == (60, "2026-05-14")
    assert body["income_certainty"] == "INCLUDE_ESTIMATED"
    body = alice.alerts(horizon_days=1, income_certainty="CONFIRMED_ONLY")
    assert (body["horizon_days"], body["horizon_end_date"]) == (1, "2026-03-16")
    assert body["income_certainty"] == "CONFIRMED_ONLY"
    assert alice.alerts(horizon_days=365)["horizon_end_date"] == "2027-03-15"


@pytest.mark.parametrize(
    "params",
    [
        {"horizon_days": 0},
        {"horizon_days": 366},
        {"horizon_days": "thirty"},
        {"income_certainty": "EVERYTHING"},
        {"severity": "LOW"},
        {"severity": "critical"},
        {"category": "NOT_A_CATEGORY"},
        {"safety_buffer_inr": "100.00"},  # the alerts always use the profile's buffer
        {"unexpected": "1"},
    ],
)
def test_invalid_query_parameters_are_422(alice: User, params: dict[str, Any]) -> None:
    assert_error(alice.request("GET", "/alerts", params=params), 422, "VALIDATION_ERROR")


@pytest.mark.parametrize("category", CATEGORIES)
def test_every_category_is_a_valid_filter(alice: User, category: str) -> None:
    body = alice.alerts(category=category)
    assert body["category_filter"] == category
    assert list(body["summary"]["by_category"]) == list(CATEGORIES)


# --- Isolation, access and read-only ----------------------------------------------------------


def test_another_users_alerts_are_invisible(alice: User, bob: User) -> None:
    ids = seed_data_quality(alice)
    assert bob.alerts()["alerts"] == []
    assert bob.alerts()["summary"]["total_count"] == 0

    bob_wallet = bob.account("Bob wallet", "WALLET")
    bob_body = bob.alerts()
    assert [a["alert_key"] for a in bob_body["alerts"]] == [f"STALE_SNAPSHOT:{bob_wallet}"]
    leaked = [value for value in ids.values() if value in str(bob_body)]
    assert leaked == []
    alice_body = alice.alerts()
    assert alice_body["summary"]["total_count"] == 8  # unaffected by bob
    assert bob_wallet not in str(alice_body)


def test_alerts_require_a_token(client: TestClient) -> None:
    assert client.get("/api/v1/alerts").status_code == 401


def test_alerts_are_refused_while_deletion_is_in_progress(
    alice: User, admin_conn: Connection
) -> None:
    alice.account("HDFC")
    admin_conn.rollback()
    admin_conn.execute(
        text("UPDATE app.user_profiles SET deletion_requested_at = now() WHERE user_id = :u"),
        {"u": alice.id},
    )
    admin_conn.commit()
    assert_error(alice.request("GET", "/alerts"), 403, "ACCOUNT_DELETION_IN_PROGRESS")
    assert_error(
        alice.request("GET", "/alerts", params={"severity": "NOPE"}),
        403,
        "ACCOUNT_DELETION_IN_PROGRESS",
    )


def test_reading_alerts_writes_nothing(alice: User, admin_conn: Connection) -> None:
    seed_data_quality(alice)
    seed_cash_alerts(alice)
    before = table_fingerprints(admin_conn)
    for params in (
        {},
        {"horizon_days": 365, "income_certainty": "INCLUDE_ESTIMATED"},
        {"severity": "CRITICAL"},
        {"category": "POTENTIAL_DOUBLE_COUNT"},
    ):
        alice.alerts(**params)
    assert table_fingerprints(admin_conn) == before


STRING_SHAPES = {"INR": MONEY, "PERCENT": MONEY, "DATE": ISO_DATE, "MONTH": MONTH}


def has_shape(kind: str, value: Any) -> bool:
    if kind in STRING_SHAPES:
        return isinstance(value, str) and STRING_SHAPES[kind].fullmatch(value) is not None
    if kind == "INT":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "BOOL":
        return isinstance(value, bool)
    if kind == "ID":
        return isinstance(value, str) and str(uuid.UUID(value)) == value
    return kind == "TEXT" and isinstance(value, str)


def test_every_value_has_its_documented_shape(alice: User) -> None:
    seed_data_quality(alice)
    seed_cash_alerts(alice)
    body = alice.alerts(horizon_days=90)
    assert body["summary"]["total_count"] == len(body["alerts"]) >= 10
    for alert in body["alerts"]:
        assert alert["category"] in CATEGORIES
        assert alert["amount_inr"] is None or MONEY.fullmatch(alert["amount_inr"])
        assert alert["relevant_date"] is None or ISO_DATE.fullmatch(alert["relevant_date"])
        for item in alert["evidence"]:
            assert set(item) == {"key", "kind", "value"}
            assert item["value"] is None or has_shape(item["kind"], item["value"]), item
    assert MONEY.fullmatch(body["safety_buffer_inr"])
