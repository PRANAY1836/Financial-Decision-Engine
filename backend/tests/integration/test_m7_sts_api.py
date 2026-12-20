"""``GET /api/v1/sts`` end to end on PostgreSQL 16 (Milestone 7).

JWT -> fde_api_role -> SET LOCAL ROLE fde_rls_user -> RLS. The service clock is
pinned: 2026-03-15 06:00 UTC, so ``d0`` = 2026-03-15 in Asia/Kolkata. Every
expected amount is worked out by hand in the comments.
"""

from __future__ import annotations

import re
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

NOW = datetime(2026, 3, 15, 6, 0, tzinfo=UTC)
D0 = date(2026, 3, 15)
MONEY = re.compile(r"^-?\d+\.\d{2}$")


def day(offset: int) -> str:
    return (D0 + timedelta(days=offset)).isoformat()


@pytest.fixture(scope="module")
def key() -> SigningKey:
    return rsa_signing_key("it-m7-sts")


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

    def sts(self, **params: Any) -> Any:
        response = self.request("GET", "/sts", params=params)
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


def seed_household(user: User) -> dict[str, str]:
    """Two active accounts and an archived one, with every kind of input the engine reads."""
    hdfc = user.account("HDFC Savings")
    cash = user.account("Cash", "CASH")
    old = user.account("Old Bank")

    snap_hdfc = user.snapshot(hdfc, "50000.00", "END_OF_DAY", "2026-03-10")
    user.snapshot(cash, "2000.00", "START_OF_DAY", "2026-03-14")
    user.snapshot(old, "100000.00", "START_OF_DAY", "2026-03-14")

    user.txn(hdfc, "1000.00", "2026-03-09")  # before the END_OF_DAY snapshot: covered
    user.txn(hdfc, "2500.00", "2026-03-12")  # after it: applied
    excluded = user.txn(hdfc, "700.00", "2026-03-09")  # covered by date, decision applies it
    included = user.txn(hdfc, "300.00", "2026-03-12")  # applied by date, decision skips it
    user.txn(hdfc, "5000.00", "2026-03-13", txn_type="INCOME", status="PENDING")  # ignored
    voided = user.txn(hdfc, "9999.00", "2026-03-13")
    user.ok("POST", f"/transactions/{voided}/void", {"void_reason": "typo"})
    base = f"/accounts/{hdfc}/snapshots/{snap_hdfc}/decisions"
    user.ok("PUT", f"{base}/{excluded}", {"decision": "EXCLUDED_FROM_SNAPSHOT"})
    user.ok("PUT", f"{base}/{included}", {"decision": "INCLUDED_IN_SNAPSHOT"})

    transfer = {
        "from_account_id": hdfc,
        "to_account_id": cash,
        "amount_inr": "3000.00",
        "transfer_date": "2026-03-14",
    }
    user.ok("POST", "/transfers", transfer, 201)

    # Paid in cash on 14 March with no transaction: counts (START_OF_DAY snapshot that day).
    milk = user.occurrence(cash, "Milk", "EXPENSE", "2026-03-14", "400.00")
    settle = {"settled_date": "2026-03-14", "settled_amount_inr": "400.00"}
    user.ok("POST", f"/occurrences/{milk}/settle-manual", settle)

    user.occurrence(hdfc, "Rent", "EXPENSE", "2026-03-20", "20000.00")
    user.occurrence(hdfc, "Electricity", "EXPENSE", "2026-02-01", "1500.00")  # 42 days late
    user.occurrence(hdfc, "Salary", "INCOME", "2026-04-01", "60000.00", certainty="CONFIRMED")
    user.occurrence(hdfc, "Bonus", "INCOME", "2026-03-18", "10000.00", certainty="ESTIMATED")
    gym = user.occurrence(hdfc, "Gym", "EXPENSE", "2026-03-17", "800.00")
    user.ok("POST", f"/occurrences/{gym}/skip", {})
    user.occurrence(old, "Old loan", "EXPENSE", "2026-03-16", "50000.00")  # archived: ignored

    goal = user.ok("POST", "/savings-goals", {"name": "Trip", "target_amount_inr": "90000.00"}, 201)
    allocations = f"/savings-goals/{goal['id']}/allocations"
    user.ok("POST", allocations, {"allocation_date": "2026-03-16", "amount_inr": "5000.00"}, 201)
    skipped = user.ok(
        "POST", allocations, {"allocation_date": "2026-03-16", "amount_inr": "9000.00"}, 201
    )
    user.ok("PATCH", f"/savings-allocations/{skipped['id']}", {"status": "SKIPPED"})

    user.ok("PATCH", f"/accounts/{old}", {"is_archived": True})
    return {"hdfc": hdfc, "cash": cash, "old": old}


def test_sts_end_to_end_with_profile_defaults(alice: User) -> None:
    ids = seed_household(alice)
    body = alice.sts()

    assert body["as_of"] == "2026-03-15T06:00:00Z"
    assert (body["d0"], body["timezone"]) == ("2026-03-15", "Asia/Kolkata")
    assert (body["horizon_days"], body["income_certainty"]) == (30, "CONFIRMED_ONLY")
    assert (body["includes_estimated_income"], body["safety_buffer_inr"]) == (False, "0.00")

    # HDFC: 50000 - 2500 - 700 (excluded decision) - 3000 (transfer) = 43800.
    # Cash: 2000 + 3000 (transfer, START_OF_DAY same day) - 400 (manual settlement) = 4600.
    assert body["current_liquid_balance_inr"] == "48400.00"
    assert body["total_earmarked_inr"] == "0.00"  # the earmark starts tomorrow
    assert body["earmarked_through_horizon_inr"] == "5000.00"
    assert body["current_unencumbered_balance_inr"] == "48400.00"

    # d0: overdue electricity 1500 -> 46900. 16 Mar: earmark 5000 -> U 41900.
    # 20 Mar: rent 20000 -> L 26900, U 21900. 1 Apr: salary +60000 (ESTIMATED bonus excluded).
    assert body["min_liquid_balance_inr"] == "26900.00"
    assert body["min_liquid_balance_date"] == "2026-03-20"
    assert body["min_unencumbered_balance_inr"] == "21900.00"
    assert body["binding_trough_date"] == "2026-03-20"
    assert body["safe_to_spend_inr"] == "21900.00"
    drivers = [(d["kind"], d["title"], d["amount_inr"], d["date"]) for d in body["binding_drivers"]]
    assert drivers == [
        ("SCHEDULED_EXPENSE", "Rent", "20000.00", "2026-03-20"),
        ("EARMARK", "Trip", "5000.00", "2026-03-16"),
        ("SCHEDULED_EXPENSE", "Electricity", "1500.00", "2026-03-15"),
    ]
    assert body["binding_drivers"][2]["is_overdue"] is True
    assert body["binding_drivers"][1]["account_id"] is None

    cliff = body["horizon_cliff"]
    assert cliff["triggered"] is False
    assert (
        cliff["lookahead_days"],
        cliff["lookahead_start_date"],
        cliff["lookahead_end_date"],
    ) == (
        7,
        "2026-04-15",
        "2026-04-21",
    )
    assert cliff["cliff_date"] is None
    assert cliff["cliff_safe_sts_inr"] == "21900.00"

    summaries = {s["name"]: s for s in body["account_summaries"]}
    assert list(summaries) == ["Cash", "HDFC Savings"]  # archived Old Bank left out
    assert summaries["HDFC Savings"]["account_id"] == ids["hdfc"]
    assert summaries["HDFC Savings"]["current_liquid_balance_inr"] == "43800.00"
    assert summaries["HDFC Savings"]["min_projected_liquid_balance_inr"] == "22300.00"
    assert summaries["HDFC Savings"]["min_balance_date"] == "2026-03-20"
    assert summaries["Cash"]["current_liquid_balance_inr"] == "4600.00"
    assert summaries["Cash"]["freshness_status"] == "FRESH"
    assert not any(s["has_account_shortfall"] for s in body["account_summaries"])

    assert body["warnings_summary"] == {
        "missing_snapshot_count": 0,
        "stale_warning_count": 0,
        "stale_critical_count": 0,
        "overdue_expense_count": 1,
        "severely_overdue_expense_count": 1,
        "overdue_income_count": 0,
        "same_day_collision_count": 0,
        "ambiguous_same_day_txn_count": 0,
        "account_shortfall_count": 0,
    }

    curve = body["daily_curve"]
    assert len(curve) == 31
    assert len(body["lookahead_curve"]) == 7
    assert curve[0] == {
        "date": "2026-03-15",
        "opening_liquid_inr": "48400.00",
        "outflows_inr": "1500.00",
        "inflows_inr": "0.00",
        "trough_liquid_inr": "46900.00",
        "closing_liquid_inr": "46900.00",
        "earmarked_cumulative_inr": "0.00",
        "trough_unencumbered_inr": "46900.00",
        "closing_unencumbered_inr": "46900.00",
        "same_day_collision": False,
    }
    salary_day = next(p for p in curve if p["date"] == "2026-04-01")
    assert (salary_day["inflows_inr"], salary_day["closing_unencumbered_inr"]) == (
        "60000.00",
        "81900.00",
    )


def test_query_overrides_estimated_income_and_buffer(alice: User) -> None:
    seed_household(alice)
    body = alice.sts(horizon_days=7, income_certainty="INCLUDE_ESTIMATED", safety_buffer_inr="2000")
    assert (body["horizon_days"], body["income_certainty"]) == (7, "INCLUDE_ESTIMATED")
    assert (body["includes_estimated_income"], body["safety_buffer_inr"]) == (True, "2000.00")
    # 18 Mar: +10000 bonus; 20 Mar: U = 41900 + 10000 - 20000 = 31900; STS = 31900 - 2000.
    assert body["min_unencumbered_balance_inr"] == "31900.00"
    assert body["safe_to_spend_inr"] == "29900.00"
    assert len(body["daily_curve"]) == 8
    assert body["lookahead_curve"][-1]["date"] == "2026-03-29"


def test_rent_just_past_a_short_horizon_triggers_the_cliff(alice: User) -> None:
    seed_household(alice)
    body = alice.sts(horizon_days=3)  # horizon 15-18 Mar, lookahead 19-25 Mar
    assert body["min_unencumbered_balance_inr"] == "41900.00"
    assert body["safe_to_spend_inr"] == "41900.00"
    cliff = body["horizon_cliff"]
    assert cliff["triggered"] is True
    assert cliff["cliff_date"] == "2026-03-20"
    assert cliff["lookahead_min_unencumbered_inr"] == "21900.00"
    assert cliff["projected_unencumbered_after_sts_inr"] == "-20000.00"  # 21900 - 41900
    assert cliff["cliff_safe_sts_inr"] == "21900.00"


def test_recurring_rule_occurrences_enter_the_projection(alice: User) -> None:
    account = alice.account("HDFC")
    alice.snapshot(account, "10000.00", "START_OF_DAY", "2026-03-15")
    rule = {"account_id": account, "cadence": "MONTHLY"}
    phone = alice.ok(
        "POST",
        "/recurring-rules",
        {
            **rule,
            "title": "Phone",
            "rule_type": "EXPENSE",
            "amount_inr": "999.00",
            "anchor_date": "2026-03-25",
        },
        201,
    )
    alice.ok(
        "POST",
        "/recurring-rules",
        {
            **rule,
            "title": "Salary",
            "rule_type": "INCOME",
            "amount_inr": "50000.00",
            "anchor_date": "2026-04-10",
            "certainty": "CONFIRMED",
        },
        201,
    )
    body = alice.sts()  # horizon 15 Mar - 14 Apr; the next phone bill (25 Apr) is past day 37
    # 25 Mar: 10000 - 999 = 9001; 10 Apr: +50000.
    assert body["min_unencumbered_balance_inr"] == "9001.00"
    assert body["binding_trough_date"] == "2026-03-25"
    assert body["safe_to_spend_inr"] == "9001.00"
    assert [(d["title"], d["amount_inr"]) for d in body["binding_drivers"]] == [("Phone", "999.00")]
    assert body["horizon_cliff"]["triggered"] is False

    listed = alice.request("GET", "/occurrences", params={"rule_id": phone["id"], "limit": 200})
    first = next(o for o in listed.json() if o["expected_date"] == "2026-03-25")
    alice.ok("POST", f"/occurrences/{first['id']}/skip", {})
    assert alice.sts()["safe_to_spend_inr"] == "10000.00"  # a skipped occurrence never counts


def test_a_365_day_horizon_looks_ahead_to_day_372(alice: User) -> None:
    account = alice.account("HDFC")
    alice.snapshot(account, "50000.00", "START_OF_DAY", "2026-03-15")
    alice.occurrence(account, "Insurance", "EXPENSE", day(370), "40000.00")
    body = alice.sts(horizon_days=365, safety_buffer_inr="1000.00")
    assert body["daily_curve"][-1]["date"] == day(365)
    assert [p["date"] for p in body["lookahead_curve"]] == [day(n) for n in range(366, 373)]
    cliff = body["horizon_cliff"]
    assert (cliff["triggered"], cliff["cliff_date"]) == (True, "2027-03-20")
    assert cliff["cliff_safe_sts_inr"] == "9000.00"  # 50000 - 40000 - 1000
    assert body["safe_to_spend_inr"] == "49000.00"


def test_warnings_missing_stale_ambiguous_and_account_shortfall(alice: User) -> None:
    wallet = alice.account("Wallet", "WALLET")  # no snapshot
    alice.txn(wallet, "200.00", "2026-03-01")
    savings = alice.account("Savings")
    alice.snapshot(
        savings,
        "1000.00",
        "AS_OF_TIMESTAMP",
        "2026-03-12",
        snapshot_time_at="2026-03-12T06:30:00Z",  # 12:00 IST
    )
    untimed = alice.txn(savings, "50.00", "2026-03-12")
    alice.txn(savings, "20.00", "2026-03-12", txn_time_at="2026-03-12T07:30:00Z")  # 13:00 IST
    stale = alice.account("Stale")
    alice.snapshot(stale, "10000.00", "START_OF_DAY", "2026-02-01")
    alice.occurrence(stale, "Late income", "INCOME", "2026-03-01", "500.00", certainty="CONFIRMED")

    body = alice.sts()
    summaries = {s["name"]: s for s in body["account_summaries"]}
    assert summaries["Wallet"]["missing_snapshot"] is True
    assert summaries["Wallet"]["freshness_status"] == "MISSING"
    assert summaries["Wallet"]["current_liquid_balance_inr"] == "-200.00"
    assert summaries["Wallet"]["has_account_shortfall"] is True
    assert summaries["Savings"]["current_liquid_balance_inr"] == "980.00"  # 1000 - 20
    assert summaries["Savings"]["ambiguous_same_day_txn_ids"] == [untimed]
    assert summaries["Stale"]["freshness_status"] == "CRITICAL"
    # Aggregate stays positive (10780) while the wallet is short.
    assert body["current_liquid_balance_inr"] == "10780.00"
    assert body["warnings_summary"] == {
        "missing_snapshot_count": 1,
        "stale_warning_count": 0,
        "stale_critical_count": 1,
        "overdue_expense_count": 0,
        "severely_overdue_expense_count": 0,
        "overdue_income_count": 1,
        "same_day_collision_count": 0,
        "ambiguous_same_day_txn_count": 1,
        "account_shortfall_count": 1,
    }


def test_profile_defaults_apply_and_query_parameters_win(alice: User) -> None:
    account = alice.account("HDFC")
    alice.snapshot(account, "5000.00", "START_OF_DAY", "2026-03-15")
    alice.ok(
        "PATCH",
        "/me",
        {
            "safety_buffer_inr": "1000.00",
            "default_horizon_days": 60,
            "default_income_certainty": "INCLUDE_ESTIMATED",
        },
    )
    body = alice.sts()
    assert (body["horizon_days"], body["income_certainty"]) == (60, "INCLUDE_ESTIMATED")
    assert (body["safety_buffer_inr"], body["safe_to_spend_inr"]) == ("1000.00", "4000.00")
    assert len(body["daily_curve"]) == 61
    body = alice.sts(horizon_days=14, income_certainty="CONFIRMED_ONLY", safety_buffer_inr="0")
    assert (body["horizon_days"], body["income_certainty"]) == (14, "CONFIRMED_ONLY")
    assert (body["safety_buffer_inr"], body["safe_to_spend_inr"]) == ("0.00", "5000.00")


@pytest.mark.parametrize(
    "params",
    [
        {"horizon_days": 0},
        {"horizon_days": 366},
        {"horizon_days": "thirty"},
        {"income_certainty": "EVERYTHING"},
        {"safety_buffer_inr": "-1.00"},
        {"safety_buffer_inr": "1.234"},
        {"safety_buffer_inr": "1e3"},
        {"safety_buffer_inr": "NaN"},
        {"unexpected": "1"},
    ],
)
def test_invalid_query_parameters_are_422(alice: User, params: dict[str, Any]) -> None:
    assert_error(alice.request("GET", "/sts", params=params), 422, "VALIDATION_ERROR")


def test_another_users_data_is_invisible(alice: User, bob: User) -> None:
    seed_household(alice)
    body = bob.sts()
    assert body["account_summaries"] == []
    assert body["binding_drivers"] == []
    assert (body["current_liquid_balance_inr"], body["safe_to_spend_inr"]) == ("0.00", "0.00")
    assert all(
        p["trough_unencumbered_inr"] == "0.00"
        for p in body["daily_curve"] + body["lookahead_curve"]
    )
    assert alice.sts()["safe_to_spend_inr"] == "21900.00"  # unaffected by bob


def test_every_amount_is_a_two_decimal_string(alice: User) -> None:
    seed_household(alice)
    body = alice.sts(horizon_days=90)

    def walk(value: Any, key: str = "") -> None:
        if isinstance(value, dict):
            for k, v in value.items():
                walk(v, k)
        elif isinstance(value, list):
            for item in value:
                walk(item, key)
        elif key.endswith("_inr"):
            assert isinstance(value, str), (key, value)
            assert MONEY.fullmatch(value), (key, value)
        else:
            assert not isinstance(value, float), (key, value)

    walk(body)


def test_sts_requires_a_token(client: TestClient) -> None:
    response = client.get("/api/v1/sts")
    assert response.status_code == 401


def test_sts_is_refused_while_deletion_is_in_progress(alice: User, admin_conn: Connection) -> None:
    alice.account("HDFC")
    admin_conn.rollback()
    admin_conn.execute(
        text("UPDATE app.user_profiles SET deletion_requested_at = now() WHERE user_id = :u"),
        {"u": alice.id},
    )
    admin_conn.commit()
    assert_error(alice.request("GET", "/sts"), 403, "ACCOUNT_DELETION_IN_PROGRESS")
    assert_error(
        alice.request("GET", "/sts", params={"horizon_days": 999}),
        403,
        "ACCOUNT_DELETION_IN_PROGRESS",
    )
