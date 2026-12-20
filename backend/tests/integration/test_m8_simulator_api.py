"""``/api/v1/simulator`` end to end on PostgreSQL 16 (Milestone 8).

JWT -> fde_api_role -> SET LOCAL ROLE fde_rls_user -> RLS. The service clock is
pinned: 2026-03-15 06:00 UTC, so ``d0`` = 2026-03-15 in Asia/Kolkata. Every
expected amount is worked out by hand in the comments; the EMI amounts are
the frozen ADR-0010 reference vectors.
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
RATE = re.compile(r"^\d+\.\d{3}$")
UTC_STAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z$")

# Every application table, to prove that evaluating writes nothing.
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


def day(offset: int) -> str:
    return (D0 + timedelta(days=offset)).isoformat()


@pytest.fixture(scope="module")
def key() -> SigningKey:
    return rsa_signing_key("it-m8-simulator")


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

    def evaluate(self, body: dict[str, Any]) -> Any:
        return self.ok("POST", "/simulator/evaluate", body)

    def save(self, body: dict[str, Any]) -> Any:
        return self.ok("POST", "/simulator/scenarios", body, 201)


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


def seed_plan(user: User, buffer: str = "10000.00") -> None:
    """100000 today, 5000 earmarked today, a 20000 bill on day 10, a 30000 salary on day 20.

    Troughs L / U: days 0-9 100000 / 95000; days 10-20 80000 / 75000 (day 20's salary
    lands after its trough); days 21-37 110000 / 105000. Baseline STS = 75000 - buffer.
    """
    user.ok("PATCH", "/me", {"safety_buffer_inr": buffer})
    account = str(
        user.ok("POST", "/accounts", {"name": "HDFC", "account_type": "BANK_SAVINGS"}, 201)["id"]
    )
    user.ok(
        "POST",
        f"/accounts/{account}/snapshots",
        {"balance_inr": "100000.00", "boundary_mode": "START_OF_DAY", "snapshot_date": day(0)},
        201,
    )
    for title, kind, offset, amount, extra in (
        ("Rent", "EXPENSE", 10, "20000.00", {}),
        ("Salary", "INCOME", 20, "30000.00", {"certainty": "CONFIRMED"}),
    ):
        user.ok(
            "POST",
            "/occurrences",
            {
                "account_id": account,
                "title": title,
                "occurrence_type": kind,
                "expected_date": day(offset),
                "expected_amount_inr": amount,
                **extra,
            },
            201,
        )
    goal = user.ok("POST", "/savings-goals", {"name": "Trip", "target_amount_inr": "90000.00"}, 201)
    user.ok(
        "POST",
        f"/savings-goals/{goal['id']}/allocations",
        {"allocation_date": day(0), "amount_inr": "5000.00"},
        201,
    )


def laptop(**overrides: Any) -> dict[str, Any]:
    return {"purchase_amount_inr": "60000.00", "target_date": day(5), **overrides}


REDUCING_15 = {
    "mode": "REDUCING_BALANCE",
    "tenure_months": 6,
    "annual_interest_rate_pct": "15",
    "processing_fee_inr": "500.00",
}


def troughs(curve: list[dict[str, Any]], on: str) -> tuple[str, str]:
    point = next(p for p in curve if p["date"] == on)
    return point["trough_liquid_inr"], point["trough_unencumbered_inr"]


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


# --- stateless evaluation ----------------------------------------------------------------------


def test_cash_now_delayed_and_emi_side_by_side(alice: User) -> None:
    seed_plan(alice)
    body = alice.evaluate(laptop(emi=REDUCING_15))
    assert body["scenario_id"] is None
    assert body["as_of"] == "2026-03-15T06:00:00Z"
    assert (body["d0"], body["horizon_end_date"], body["lookahead_end_date"]) == (
        day(0),
        day(30),
        day(37),
    )
    assert (body["horizon_days"], body["income_certainty"]) == (30, "CONFIRMED_ONLY")
    assert (body["safety_buffer_inr"], body["purchase_amount_inr"]) == ("10000.00", "60000.00")

    baseline = body["baseline"]
    assert (baseline["safe_to_spend_inr"], baseline["status"]) == ("65000.00", "SAFE")
    assert (baseline["breaches_buffer"], baseline["has_shortfall"]) == (False, False)
    assert len(baseline["daily_curve"]) == 31
    assert len(baseline["lookahead_curve"]) == 7

    # Cash Now, 60000 on day 5: troughs drop by 60000 from day 5 on. Day 10: L 20000, U 15000.
    cash = body["cash_now"]
    assert cash["purchase_date"] == day(5)
    assert troughs(cash["daily_curve"], day(4)) == ("100000.00", "95000.00")
    assert troughs(cash["daily_curve"], day(5)) == ("40000.00", "35000.00")
    assert (cash["min_liquid_balance_inr"], cash["min_liquid_balance_date"]) == (
        "20000.00",
        day(10),
    )
    assert (cash["min_unencumbered_balance_inr"], cash["binding_trough_date"]) == (
        "15000.00",
        day(10),
    )
    assert cash["post_purchase_sts_inr"] == "5000.00"  # 15000 - 10000
    assert (cash["breaches_buffer"], cash["causes_shortfall"], cash["status"]) == (
        False,
        False,
        "SAFE",
    )
    assert cash["horizon_cliff"]["triggered"] is False

    delayed = body["delayed_purchase"]
    assert (delayed["requested_date"], delayed["earliest_safe_date"], delayed["delay_days"]) == (
        day(5),
        day(5),
        0,
    )
    assert delayed["impact"]["post_purchase_sts_inr"] == "5000.00"

    emi = body["emi"]
    assert emi["terms"] == {
        "mode": "REDUCING_BALANCE",
        "tenure_months": 6,
        "annual_interest_rate_pct": "15.000",
        "down_payment_inr": "0.00",
        "processing_fee_inr": "500.00",
        "apply_gst_on_interest": False,
    }
    loan = emi["loan"]
    assert [i["installment_inr"] for i in loan["schedule"]] == ["10442.03"] * 5 + ["10442.02"]
    assert (loan["total_interest_inr"], loan["total_outlay_inr"]) == ("2652.17", "63152.17")
    assert (loan["financed_principal_inr"], loan["subvention_discount_inr"]) == (
        "60000.00",
        "0.00",
    )
    assert loan["extra_cost_over_cash_inr"] == "3152.17"
    assert (loan["installment_count"], loan["first_due_date"], loan["last_due_date"]) == (
        6,
        "2026-04-20",
        "2026-09-20",
    )
    # 20 Apr is day 36 (in the 7-day lookahead); 20 May onwards is past day 37.
    assert [i["window"] for i in loan["schedule"]] == ["LOOKAHEAD"] + ["BEYOND"] * 5
    liquidity = emi["liquidity"]
    assert liquidity["upfront_outflow_inr"] == "500.00"  # the processing fee, on day 5
    assert (
        liquidity["installments_in_horizon_count"],
        liquidity["installments_in_lookahead_count"],
        liquidity["installments_beyond_window_count"],
    ) == (0, 1, 5)
    # Day 10: 80000 / 75000 - 500. Day 36: 110000 / 105000 - 500 - 10442.03.
    assert troughs(liquidity["daily_curve"], day(10)) == ("79500.00", "74500.00")
    assert troughs(liquidity["lookahead_curve"], day(36)) == ("99057.97", "94057.97")
    assert liquidity["post_emi_sts_inr"] == "64500.00"
    assert (liquidity["status"], liquidity["causes_shortfall"]) == ("SAFE", False)


def test_no_cost_emi_with_gst_matches_the_reference_vector(alice: User) -> None:
    seed_plan(alice)
    emi = {
        "mode": "NO_COST_EMI",
        "tenure_months": 6,
        "annual_interest_rate_pct": "15.000",
        "apply_gst_on_interest": True,
    }
    loan = alice.evaluate(laptop(emi=emi))["emi"]["loan"]
    assert (loan["financed_principal_inr"], loan["subvention_discount_inr"]) == (
        "57460.10",
        "2539.90",
    )
    assert [i["installment_inr"] for i in loan["schedule"]] == ["10000.00"] * 5 + ["10000.01"]
    assert [i["gst_inr"] for i in loan["schedule"]] == [
        "129.29",
        "108.40",
        "87.26",
        "65.85",
        "44.17",
        "22.22",
    ]
    assert (loan["total_gst_inr"], loan["total_outlay_inr"]) == ("457.19", "60457.20")


def test_a_purchase_that_breaches_the_buffer_waits_for_a_safe_date(alice: User) -> None:
    seed_plan(alice)
    # 70000 on day 5: day 10 U = 75000 - 70000 = 5000 < 10000. Buying on day 21 (after the
    # salary) keeps every trough >= 10000: days 21-30 105000 - 70000 = 35000, and days 0-20
    # stay at >= 75000 without it.
    body = alice.evaluate(laptop(purchase_amount_inr="70000.00"))
    assert (body["cash_now"]["status"], body["cash_now"]["breaches_buffer"]) == (
        "BREACHES_BUFFER",
        True,
    )
    assert body["cash_now"]["post_purchase_sts_inr"] == "0.00"
    delayed = body["delayed_purchase"]
    assert (delayed["earliest_safe_date"], delayed["delay_days"]) == (day(21), 16)
    assert delayed["impact"]["status"] == "SAFE"
    assert delayed["impact"]["post_purchase_sts_inr"] == "25000.00"  # 35000 - 10000
    # 100000 more than fits anywhere: no safe date within the horizon.
    never = alice.evaluate(laptop(purchase_amount_inr="100000.00"))
    assert never["cash_now"]["status"] == "SHORTFALL"
    assert never["delayed_purchase"] == {
        "requested_date": day(5),
        "earliest_safe_date": None,
        "delay_days": None,
        "impact": None,
    }
    assert never["emi"] is None


def test_profile_defaults_apply_and_the_request_wins(alice: User) -> None:
    seed_plan(alice)
    alice.ok(
        "PATCH",
        "/me",
        {"default_horizon_days": 60, "default_income_certainty": "INCLUDE_ESTIMATED"},
    )
    body = alice.evaluate(laptop())
    assert (body["horizon_days"], body["income_certainty"]) == (60, "INCLUDE_ESTIMATED")
    assert body["includes_estimated_income"] is True
    assert len(body["cash_now"]["daily_curve"]) == 61
    body = alice.evaluate(laptop(horizon_days=7, income_certainty="CONFIRMED_ONLY"))
    assert (body["horizon_days"], body["horizon_end_date"]) == (7, day(7))
    assert len(body["baseline"]["lookahead_curve"]) == 7


@pytest.mark.parametrize("target", [-1, 31])
def test_a_target_date_outside_the_horizon_is_422(alice: User, target: int) -> None:
    seed_plan(alice)
    response = alice.request("POST", "/simulator/evaluate", laptop(target_date=day(target)))
    assert_error(response, 422, "TARGET_DATE_OUT_OF_RANGE")
    assert "2026-03-15" in response.json()["error"]["message"]
    assert "2026-04-14" in response.json()["error"]["message"]
    # A longer horizon makes day 31 a valid target.
    if target == 31:
        assert alice.evaluate(laptop(target_date=day(31), horizon_days=60))["target_date"] == day(
            31
        )


@pytest.mark.parametrize(
    "body",
    [
        {"purchase_amount_inr": 60000.0, "target_date": "2026-03-20"},
        {"purchase_amount_inr": "0.00", "target_date": "2026-03-20"},
        {"purchase_amount_inr": "60000.001", "target_date": "2026-03-20"},
        {"purchase_amount_inr": "60000.00"},
        {"purchase_amount_inr": "60000.00", "target_date": "2026-03-20", "title": "x"},
        {"purchase_amount_inr": "60000.00", "target_date": "2026-03-20", "horizon_days": 0},
        {"purchase_amount_inr": "60000.00", "target_date": "2026-03-20", "horizon_days": 366},
        {"purchase_amount_inr": "60000.00", "target_date": "2026-03-20", "horizon_days": "30"},
        {"purchase_amount_inr": "60000.00", "target_date": "2026-03-20", "income_certainty": "ALL"},
        laptop(emi={**REDUCING_15, "mode": "BALLOON"}),
        laptop(emi={**REDUCING_15, "tenure_months": 0}),
        laptop(emi={**REDUCING_15, "tenure_months": 121}),
        laptop(emi={**REDUCING_15, "tenure_months": "6"}),
        laptop(emi={**REDUCING_15, "annual_interest_rate_pct": 15.5}),
        laptop(emi={**REDUCING_15, "annual_interest_rate_pct": "12.3456"}),
        laptop(emi={**REDUCING_15, "annual_interest_rate_pct": "100.5"}),
        laptop(emi={**REDUCING_15, "annual_interest_rate_pct": "-1"}),
        laptop(emi={**REDUCING_15, "annual_interest_rate_pct": "1e1"}),
        laptop(emi={**REDUCING_15, "down_payment_inr": "60000.00"}),
        laptop(emi={**REDUCING_15, "processing_fee_inr": "-1.00"}),
        laptop(emi={**REDUCING_15, "balloon_inr": "1.00"}),
        laptop(emi={"mode": "FLAT_RATE", "tenure_months": 6}),
    ],
)
def test_invalid_bodies_are_422(alice: User, body: dict[str, Any]) -> None:
    response = alice.request("POST", "/simulator/evaluate", body)
    assert_error(response, 422, "VALIDATION_ERROR")


def test_evaluating_writes_nothing(alice: User, admin_conn: Connection) -> None:
    seed_plan(alice)
    saved = alice.save({"title": "Laptop", **laptop(emi=REDUCING_15)})
    before = table_fingerprints(admin_conn)
    alice.evaluate(laptop(emi=REDUCING_15))
    alice.evaluate(laptop(purchase_amount_inr="100000.00"))
    alice.ok("POST", f"/simulator/scenarios/{saved['id']}/evaluate")
    alice.ok("GET", "/simulator/scenarios")
    assert table_fingerprints(admin_conn) == before


# --- saved scenarios ---------------------------------------------------------------------------


def test_saved_scenario_lifecycle(alice: User) -> None:
    seed_plan(alice)
    created = alice.save(
        {"title": "  Laptop  ", "notes": "  Diwali sale  ", **laptop(emi=REDUCING_15)}
    )
    assert created["title"] == "Laptop"
    assert created["notes"] == "Diwali sale"
    assert (created["horizon_days"], created["income_certainty"]) == (30, "CONFIRMED_ONLY")
    assert created["emi"]["annual_interest_rate_pct"] == "15.000"
    assert created["is_archived"] is False
    assert UTC_STAMP.match(created["created_at"])
    assert UTC_STAMP.match(created["updated_at"])
    scenario_id = created["id"]

    assert alice.ok("GET", f"/simulator/scenarios/{scenario_id}") == created
    assert [s["id"] for s in alice.ok("GET", "/simulator/scenarios")] == [scenario_id]

    evaluated = alice.ok("POST", f"/simulator/scenarios/{scenario_id}/evaluate")
    stateless = alice.evaluate(laptop(emi=REDUCING_15))
    assert evaluated["scenario_id"] == scenario_id
    assert {**evaluated, "scenario_id": None} == stateless

    archived = alice.ok("POST", f"/simulator/scenarios/{scenario_id}/archive")
    assert archived["is_archived"] is True
    again = alice.ok("POST", f"/simulator/scenarios/{scenario_id}/archive")  # idempotent
    assert again == archived
    assert alice.ok("GET", "/simulator/scenarios") == []
    response = alice.request("GET", "/simulator/scenarios", params={"include_archived": "true"})
    assert [s["id"] for s in response.json()] == [scenario_id]
    # Archived scenarios stay readable and can still be evaluated.
    assert alice.ok("POST", f"/simulator/scenarios/{scenario_id}/evaluate")["scenario_id"] == (
        scenario_id
    )


def test_cash_only_scenarios_and_newest_first(alice: User) -> None:
    seed_plan(alice)
    first = alice.save({"title": "Phone", **laptop(purchase_amount_inr="25000.00")})
    second = alice.save({"title": "TV", **laptop(notes="   ")})
    assert (first["emi"], second["notes"]) == (None, None)
    assert [s["title"] for s in alice.ok("GET", "/simulator/scenarios")] == ["TV", "Phone"]
    assert alice.ok("POST", f"/simulator/scenarios/{first['id']}/evaluate")["emi"] is None


def test_saving_resolves_the_profile_defaults_once(alice: User) -> None:
    seed_plan(alice)
    alice.ok(
        "PATCH",
        "/me",
        {"default_horizon_days": 90, "default_income_certainty": "INCLUDE_ESTIMATED"},
    )
    saved = alice.save({"title": "Sofa", **laptop(target_date=day(60))})
    assert (saved["horizon_days"], saved["income_certainty"]) == (90, "INCLUDE_ESTIMATED")
    alice.ok(
        "PATCH", "/me", {"default_horizon_days": 30, "default_income_certainty": "CONFIRMED_ONLY"}
    )
    body = alice.ok("POST", f"/simulator/scenarios/{saved['id']}/evaluate")
    assert (body["horizon_days"], body["income_certainty"]) == (90, "INCLUDE_ESTIMATED")


@pytest.mark.parametrize(
    ("body", "status", "code"),
    [
        ({"title": "   ", **laptop()}, 422, "VALIDATION_ERROR"),
        ({"title": "x" * 161, **laptop()}, 422, "VALIDATION_ERROR"),
        ({"title": "Laptop", "notes": "n" * 2001, **laptop()}, 422, "VALIDATION_ERROR"),
        ({"title": "Laptop", "is_archived": True, **laptop()}, 422, "VALIDATION_ERROR"),
        ({**laptop()}, 422, "VALIDATION_ERROR"),
        ({"title": "Laptop", **laptop(target_date=day(31))}, 422, "TARGET_DATE_OUT_OF_RANGE"),
        ({"title": "Laptop", **laptop(target_date=day(-1))}, 422, "TARGET_DATE_OUT_OF_RANGE"),
    ],
)
def test_invalid_scenarios_are_refused(
    alice: User, body: dict[str, Any], status: int, code: str
) -> None:
    assert_error(alice.request("POST", "/simulator/scenarios", body), status, code)
    assert alice.ok("GET", "/simulator/scenarios") == []


def test_a_saved_scenario_whose_date_has_passed_is_not_evaluated(
    alice: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_plan(alice)
    saved = alice.save({"title": "Laptop", **laptop(target_date=day(0))})
    monkeypatch.setattr(clock, "utcnow", lambda: NOW + timedelta(days=2))
    response = alice.request("POST", f"/simulator/scenarios/{saved['id']}/evaluate")
    assert_error(response, 422, "TARGET_DATE_OUT_OF_RANGE")
    assert alice.ok("GET", f"/simulator/scenarios/{saved['id']}")["id"] == saved["id"]
    assert alice.ok("POST", f"/simulator/scenarios/{saved['id']}/archive")["is_archived"] is True


# --- isolation, auth, formats ------------------------------------------------------------------


def test_another_users_scenarios_are_404(alice: User, bob: User) -> None:
    seed_plan(alice)
    scenario_id = alice.save({"title": "Laptop", **laptop()})["id"]
    for method, path in (
        ("GET", f"/simulator/scenarios/{scenario_id}"),
        ("POST", f"/simulator/scenarios/{scenario_id}/evaluate"),
        ("POST", f"/simulator/scenarios/{scenario_id}/archive"),
        ("GET", "/simulator/scenarios/not-a-uuid"),
        ("GET", f"/simulator/scenarios/{uuid.uuid4()}"),
    ):
        assert_error(bob.request(method, path), 404, "NOT_FOUND")
    assert bob.ok("GET", "/simulator/scenarios") == []
    assert alice.ok("GET", f"/simulator/scenarios/{scenario_id}")["is_archived"] is False
    # Bob's baseline is his own (empty): 0.00 everywhere, so 60000 is a shortfall for him.
    assert bob.evaluate(laptop())["cash_now"]["status"] == "SHORTFALL"


ROUTES = (
    ("POST", "/simulator/evaluate"),
    ("GET", "/simulator/scenarios"),
    ("POST", "/simulator/scenarios"),
    ("GET", "/simulator/scenarios/00000000-0000-0000-0000-000000000001"),
    ("POST", "/simulator/scenarios/00000000-0000-0000-0000-000000000001/evaluate"),
    ("POST", "/simulator/scenarios/00000000-0000-0000-0000-000000000001/archive"),
)


@pytest.mark.parametrize(("method", "path"), ROUTES)
def test_every_route_requires_a_token(client: TestClient, method: str, path: str) -> None:
    response = client.request(method, f"/api/v1{path}", json=laptop())
    assert response.status_code == 401


def test_every_route_is_refused_while_deletion_is_in_progress(
    alice: User, admin_conn: Connection
) -> None:
    seed_plan(alice)
    scenario_id = alice.save({"title": "Laptop", **laptop()})["id"]
    admin_conn.rollback()
    admin_conn.execute(
        text("UPDATE app.user_profiles SET deletion_requested_at = now() WHERE user_id = :u"),
        {"u": alice.id},
    )
    admin_conn.commit()
    for method, route in ROUTES:
        path = route.replace("00000000-0000-0000-0000-000000000001", scenario_id)
        response = alice.request(method, path, {"title": "Laptop", **laptop()})
        assert_error(response, 403, "ACCOUNT_DELETION_IN_PROGRESS")


def test_every_amount_is_a_two_decimal_string(alice: User) -> None:
    seed_plan(alice)
    body = alice.evaluate(laptop(emi={**REDUCING_15, "apply_gst_on_interest": True}))
    seen: list[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for name, value in node.items():
                if name.endswith("_inr"):
                    assert isinstance(value, str), (name, value)
                    assert MONEY.match(value), (name, value)
                    seen.append(name)
                elif name == "annual_interest_rate_pct":
                    assert RATE.match(value), value
                else:
                    walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(body)
    # 4 curves x 38 points x 2 troughs + 6 instalments x 7 amounts + the headline amounts.
    assert len(seen) > 300
