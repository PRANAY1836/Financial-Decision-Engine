"""Accounts and balance snapshots end to end: JWT -> fde_api_role -> SET LOCAL ROLE -> RLS."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Connection, text

from app.main import create_app
from app.services import snapshots as snapshot_service
from tests.conftest import make_settings
from tests.integration.helpers import bearer
from tests.jwt_factory import FakeJwksEndpoint, SigningKey, rsa_signing_key

pytestmark = pytest.mark.usefixtures("clean_profiles")

KOLKATA = ZoneInfo("Asia/Kolkata")


@pytest.fixture(scope="module")
def key() -> SigningKey:
    return rsa_signing_key("it-m3-accounts")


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
        self._headers = bearer(key, self.id)

    def get(self, path: str, **kwargs: Any) -> Any:
        return self._client.get(f"/api/v1{path}", headers=self._headers, **kwargs)

    def post(self, path: str, body: Any) -> Any:
        return self._client.post(f"/api/v1{path}", headers=self._headers, json=body)

    def patch(self, path: str, body: Any) -> Any:
        return self._client.patch(f"/api/v1{path}", headers=self._headers, json=body)

    def account(self, name: str = "HDFC Savings", account_type: str = "BANK_SAVINGS") -> str:
        response = self.post("/accounts", {"name": name, "account_type": account_type})
        assert response.status_code == 201, response.text
        return str(response.json()["id"])

    def snapshot(self, account_id: str, **body: Any) -> Any:
        payload = {"balance_inr": "1000.00", "boundary_mode": "END_OF_DAY"}
        payload.update(body)
        return self.post(f"/accounts/{account_id}/snapshots", payload)


@pytest.fixture
def alice(client: TestClient, key: SigningKey) -> User:
    return User(client, key)


@pytest.fixture
def bob(client: TestClient, key: SigningKey) -> User:
    return User(client, key)


def kolkata_today() -> date:
    return datetime.now(KOLKATA).date()


def iso(value: datetime) -> str:
    return value.isoformat()


def assert_error(response: Any, status: int, code: str) -> None:
    assert response.status_code == status, response.text
    body = response.json()
    assert body["error"]["code"] == code
    assert set(body["error"]) == {"code", "message", "details", "request_id"}


# --- accounts ----------------------------------------------------------------------------------


def test_create_list_get_account(alice: User, admin_conn: Connection) -> None:
    created = alice.post("/accounts", {"name": "  HDFC Savings ", "account_type": "BANK_SAVINGS"})
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["name"] == "HDFC Savings"
    assert body["account_type"] == "BANK_SAVINGS"
    assert body["currency_code"] == "INR"
    assert body["is_archived"] is False
    assert body["latest_snapshot"] is None
    assert body["freshness_status"] == "MISSING"
    assert body["snapshot_age_days"] is None

    listed = alice.get("/accounts")
    assert listed.status_code == 200
    assert [a["id"] for a in listed.json()] == [body["id"]]
    single = alice.get(f"/accounts/{body['id']}")
    assert single.status_code == 200
    assert single.json() == listed.json()[0]

    admin_conn.rollback()
    owner = admin_conn.execute(
        text("SELECT user_id::text FROM app.accounts WHERE id = :id"), {"id": body["id"]}
    ).scalar_one()
    assert owner == alice.id


def test_duplicate_active_account_name_conflicts_case_insensitively(alice: User, bob: User) -> None:
    alice.account("Cash")
    assert_error(
        alice.post("/accounts", {"name": "CASH", "account_type": "CASH"}),
        409,
        "ACCOUNT_NAME_CONFLICT",
    )
    # Another user may use the same name.
    bob.account("Cash")


def test_archive_unarchive_and_rename(alice: User) -> None:
    first = alice.account("Paytm", "WALLET")
    archived = alice.patch(f"/accounts/{first}", {"is_archived": True})
    assert archived.status_code == 200
    assert archived.json()["is_archived"] is True
    assert archived.json()["updated_at"] > archived.json()["created_at"]

    assert [a["id"] for a in alice.get("/accounts").json()] == []
    assert [
        a["id"] for a in alice.get("/accounts", params={"include_archived": "true"}).json()
    ] == [first]

    # The archived name is free again ...
    second = alice.account("paytm", "WALLET")
    # ... so unarchiving the old one now conflicts.
    assert_error(
        alice.patch(f"/accounts/{first}", {"is_archived": False}), 409, "ACCOUNT_NAME_CONFLICT"
    )
    renamed = alice.patch(f"/accounts/{first}", {"name": "Paytm (old)", "is_archived": False})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "Paytm (old)"
    assert renamed.json()["is_archived"] is False
    retyped = alice.patch(f"/accounts/{second}", {"account_type": "CASH"})
    assert retyped.json()["account_type"] == "CASH"


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"name": ""},
        {"is_archived": None},
        {"currency_code": "USD"},
        {"user_id": "00000000-0000-0000-0000-000000000000"},
        {"account_type": "CREDIT_CARD"},
    ],
)
def test_account_patch_validation(alice: User, body: dict[str, Any]) -> None:
    account_id = alice.account()
    assert_error(alice.patch(f"/accounts/{account_id}", body), 422, "VALIDATION_ERROR")


# --- cross-user (IDOR) -----------------------------------------------------------------------


def test_other_users_resources_are_404_never_403(alice: User, bob: User) -> None:
    account_id = alice.account()
    yesterday = str(kolkata_today() - timedelta(days=1))
    assert alice.snapshot(account_id, snapshot_date=yesterday).status_code == 201

    attempts = [
        bob.get(f"/accounts/{account_id}"),
        bob.patch(f"/accounts/{account_id}", {"name": "mine now"}),
        bob.patch(f"/accounts/{account_id}", {"is_archived": True}),
        bob.get(f"/accounts/{account_id}/snapshots"),
        bob.snapshot(account_id, snapshot_date=yesterday),
    ]
    for response in attempts:
        assert_error(response, 404, "NOT_FOUND")
    assert bob.get("/accounts").json() == []

    # Alice's data is untouched.
    account = alice.get(f"/accounts/{account_id}").json()
    assert account["name"] == "HDFC Savings"
    assert account["is_archived"] is False
    assert len(alice.get(f"/accounts/{account_id}/snapshots").json()) == 1


@pytest.mark.parametrize("bad_id", [str(uuid.uuid4()), "not-a-uuid", "1"])
def test_unknown_or_malformed_ids_are_404(alice: User, bad_id: str) -> None:
    assert_error(alice.get(f"/accounts/{bad_id}"), 404, "NOT_FOUND")
    assert_error(alice.patch(f"/accounts/{bad_id}", {"name": "x"}), 404, "NOT_FOUND")
    assert_error(alice.get(f"/accounts/{bad_id}/snapshots"), 404, "NOT_FOUND")
    assert_error(alice.snapshot(bad_id, snapshot_date="2026-01-01"), 404, "NOT_FOUND")


# --- snapshots -------------------------------------------------------------------------------


def test_record_snapshot_end_of_day_in_profile_timezone(
    alice: User, admin_conn: Connection
) -> None:
    account_id = alice.account()
    day = kolkata_today() - timedelta(days=1)
    response = alice.snapshot(
        account_id, balance_inr="12500.5", snapshot_date=str(day), note=" after rent "
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["balance_inr"] == "12500.50"
    assert '"balance_inr":"12500.50"' in response.text
    assert body["balance_basis"] == "AVAILABLE"
    assert body["boundary_mode"] == "END_OF_DAY"
    assert body["cutoff_rank"] == 3
    assert body["snapshot_timezone"] == "Asia/Kolkata"  # profile default
    assert body["snapshot_time_at"] is None
    assert body["note"] == "after rent"
    expected = datetime.combine(day + timedelta(days=1), datetime.min.time(), KOLKATA) - timedelta(
        microseconds=1
    )
    assert datetime.fromisoformat(body["normalized_effective_at"]) == expected

    admin_conn.rollback()
    row = (
        admin_conn.execute(
            text("SELECT * FROM app.balance_snapshots WHERE id = :id"), {"id": body["id"]}
        )
        .mappings()
        .one()
    )
    assert row["balance_inr"] == Decimal("12500.50")
    assert str(row["user_id"]) == alice.id
    assert row["normalized_effective_at"] == expected

    account = alice.get(f"/accounts/{account_id}").json()
    assert account["latest_snapshot"]["id"] == body["id"]
    assert account["freshness_status"] == "FRESH"


def test_snapshot_timezone_defaults_to_the_profile_timezone(alice: User) -> None:
    assert alice.patch("/me", {"timezone": "America/New_York"}).status_code == 200
    account_id = alice.account()
    response = alice.snapshot(
        account_id, boundary_mode="START_OF_DAY", snapshot_date="2026-03-08", balance_basis="LEDGER"
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["snapshot_timezone"] == "America/New_York"
    assert body["cutoff_rank"] == 1
    assert body["balance_basis"] == "LEDGER"
    assert datetime.fromisoformat(body["normalized_effective_at"]) == datetime(
        2026, 3, 8, 5, 0, tzinfo=UTC
    )


def test_as_of_timestamp_snapshot_and_date_mismatch(alice: User) -> None:
    account_id = alice.account()
    at = datetime(2026, 12, 1, 9, 15, tzinfo=KOLKATA)
    ok = alice.snapshot(
        account_id,
        boundary_mode="AS_OF_TIMESTAMP",
        snapshot_date="2026-12-01",
        snapshot_time_at=iso(at),
        snapshot_timezone="Asia/Kolkata",
    )
    assert ok.status_code == 201, ok.text
    assert ok.json()["cutoff_rank"] == 2
    assert datetime.fromisoformat(ok.json()["snapshot_time_at"]) == at
    assert datetime.fromisoformat(ok.json()["normalized_effective_at"]) == at

    # 01:00 IST on 2 Dec is still 1 Dec in UTC: the local date decides.
    mismatch = alice.snapshot(
        account_id,
        boundary_mode="AS_OF_TIMESTAMP",
        snapshot_date="2026-12-01",
        snapshot_time_at=iso(datetime(2026, 12, 2, 1, 0, tzinfo=KOLKATA)),
        snapshot_timezone="Asia/Kolkata",
    )
    assert_error(mismatch, 422, "SNAPSHOT_DATE_MISMATCH")


def test_future_boundary_is_rejected_by_the_service(alice: User, admin_conn: Connection) -> None:
    account_id = alice.account()
    tomorrow = kolkata_today() + timedelta(days=1)
    for body in (
        {"boundary_mode": "START_OF_DAY", "snapshot_date": str(tomorrow + timedelta(days=1))},
        {"boundary_mode": "END_OF_DAY", "snapshot_date": str(kolkata_today())},
        {
            "boundary_mode": "AS_OF_TIMESTAMP",
            "snapshot_date": str(datetime.now(KOLKATA).date()),
            "snapshot_time_at": iso(datetime.now(UTC) + timedelta(minutes=1)),
        },
    ):
        response = alice.snapshot(account_id, **body)
        if response.status_code == 422 and response.json()["error"]["code"] == (
            "SNAPSHOT_DATE_MISMATCH"
        ):
            continue  # only when the run straddles local midnight
        assert_error(response, 422, "SNAPSHOT_BOUNDARY_IN_FUTURE")

    admin_conn.rollback()
    count = admin_conn.execute(
        text("SELECT count(*) FROM app.balance_snapshots WHERE account_id = :a"), {"a": account_id}
    ).scalar_one()
    assert count == 0


def test_database_trigger_rejection_is_translated_to_422(
    alice: User, admin_conn: Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the API clock an hour fast, only the PostgreSQL trigger can catch the boundary."""
    account_id = alice.account()
    real_now = datetime.now(UTC)
    monkeypatch.setattr(snapshot_service, "utcnow", lambda: real_now + timedelta(hours=1))
    future = real_now + timedelta(minutes=10)  # passes the skewed service check
    response = alice.snapshot(
        account_id,
        boundary_mode="AS_OF_TIMESTAMP",
        snapshot_date=str(future.date()),
        snapshot_time_at=iso(future),
        snapshot_timezone="UTC",
    )
    assert_error(response, 422, "SNAPSHOT_BOUNDARY_IN_FUTURE")
    assert "FDE01" not in response.text  # no SQLSTATE or SQL leaks to the client
    admin_conn.rollback()
    assert (
        admin_conn.execute(
            text("SELECT count(*) FROM app.balance_snapshots WHERE account_id = :a"),
            {"a": account_id},
        ).scalar_one()
        == 0
    )


def test_snapshot_on_archived_account_conflicts(alice: User) -> None:
    account_id = alice.account()
    alice.patch(f"/accounts/{account_id}", {"is_archived": True})
    assert_error(alice.snapshot(account_id, snapshot_date="2026-01-01"), 409, "ACCOUNT_ARCHIVED")


@pytest.mark.parametrize(
    "body",
    [
        {"balance_inr": 1000.5, "snapshot_date": "2026-01-01"},
        {"balance_inr": "1000.555", "snapshot_date": "2026-01-01"},
        {"snapshot_date": "2026-01-01", "cutoff_rank": 1},
        {"snapshot_date": "2026-01-01", "normalized_effective_at": "2020-01-01T00:00:00Z"},
        {"snapshot_date": "2026-01-01", "snapshot_time_at": "2026-01-01T10:00:00Z"},
        {"snapshot_date": "2026-01-01", "boundary_mode": "AS_OF_TIMESTAMP"},
        {"snapshot_date": "2026-01-01", "snapshot_timezone": "Not/AZone"},
        {"snapshot_date": "2026-01-01", "balance_basis": "PENDING"},
    ],
)
def test_snapshot_validation_errors(alice: User, body: dict[str, Any]) -> None:
    account_id = alice.account()
    assert_error(alice.snapshot(account_id, **body), 422, "VALIDATION_ERROR")


def test_negative_balance_is_allowed_for_overdrafts(alice: User) -> None:
    account_id = alice.account("ICICI Current", "BANK_CURRENT")
    response = alice.snapshot(account_id, balance_inr="-2500.75", snapshot_date="2026-01-01")
    assert response.status_code == 201, response.text
    assert response.json()["balance_inr"] == "-2500.75"


# --- anchor ordering and freshness -----------------------------------------------------------


def test_anchor_tie_breaking_on_the_same_kolkata_date(alice: User) -> None:
    day = kolkata_today() - timedelta(days=2)
    midnight = datetime.combine(day, datetime.min.time(), KOLKATA)
    last_us = datetime.combine(day + timedelta(days=1), datetime.min.time(), KOLKATA) - timedelta(
        microseconds=1
    )

    # START_OF_DAY vs AS_OF_TIMESTAMP at the same instant (local midnight): rank 2 wins.
    a1 = alice.account("Tie A")
    as_of_midnight = alice.snapshot(
        a1, boundary_mode="AS_OF_TIMESTAMP", snapshot_date=str(day), snapshot_time_at=iso(midnight)
    ).json()
    start = alice.snapshot(a1, boundary_mode="START_OF_DAY", snapshot_date=str(day)).json()
    assert start["normalized_effective_at"] == as_of_midnight["normalized_effective_at"]
    assert alice.get(f"/accounts/{a1}").json()["latest_snapshot"]["id"] == as_of_midnight["id"]

    # END_OF_DAY vs AS_OF_TIMESTAMP at 23:59:59.999999: rank 3 wins even when recorded first.
    a2 = alice.account("Tie B")
    end = alice.snapshot(a2, boundary_mode="END_OF_DAY", snapshot_date=str(day)).json()
    as_of_last = alice.snapshot(
        a2, boundary_mode="AS_OF_TIMESTAMP", snapshot_date=str(day), snapshot_time_at=iso(last_us)
    ).json()
    assert end["normalized_effective_at"] == as_of_last["normalized_effective_at"]
    assert alice.get(f"/accounts/{a2}").json()["latest_snapshot"]["id"] == end["id"]

    # Same mode twice: the later recording (created_at) wins.
    a3 = alice.account("Tie C")
    alice.snapshot(a3, balance_inr="1.00", snapshot_date=str(day))
    newer = alice.snapshot(a3, balance_inr="2.00", snapshot_date=str(day)).json()
    latest = alice.get(f"/accounts/{a3}").json()["latest_snapshot"]
    assert (latest["id"], latest["balance_inr"]) == (newer["id"], "2.00")

    # The three modes on one date: END_OF_DAY is the latest boundary.
    a4 = alice.account("Modes")
    noon = datetime.combine(day, datetime.min.time(), KOLKATA) + timedelta(hours=12)
    ids = [
        alice.snapshot(a4, boundary_mode="END_OF_DAY", snapshot_date=str(day)).json()["id"],
        alice.snapshot(
            a4, boundary_mode="AS_OF_TIMESTAMP", snapshot_date=str(day), snapshot_time_at=iso(noon)
        ).json()["id"],
        alice.snapshot(a4, boundary_mode="START_OF_DAY", snapshot_date=str(day)).json()["id"],
    ]
    listed = alice.get(f"/accounts/{a4}/snapshots").json()
    assert [s["id"] for s in listed] == ids  # END (rank 3), AS_OF noon, START
    assert [s["cutoff_rank"] for s in listed] == [3, 2, 1]
    assert alice.get(f"/accounts/{a4}").json()["latest_snapshot"]["id"] == ids[0]

    # The account list uses the same anchor rule for every account at once.
    anchors = {a["id"]: a["latest_snapshot"]["id"] for a in alice.get("/accounts").json()}
    assert anchors == {a1: as_of_midnight["id"], a2: end["id"], a3: newer["id"], a4: ids[0]}


def test_snapshot_within_the_tolerance_is_not_yet_the_anchor(alice: User) -> None:
    account_id = alice.account()
    soon = datetime.now(UTC) + timedelta(seconds=3)
    response = alice.snapshot(
        account_id,
        boundary_mode="AS_OF_TIMESTAMP",
        snapshot_date=str(soon.date()),
        snapshot_time_at=iso(soon),
        snapshot_timezone="UTC",
    )
    assert response.status_code == 201, response.text
    account = alice.get(f"/accounts/{account_id}").json()
    if datetime.now(UTC) < soon:  # still in the future when listed
        assert account["latest_snapshot"] is None
        assert account["freshness_status"] == "MISSING"


@pytest.mark.parametrize(
    ("age", "status", "age_days"),
    [
        (timedelta(days=6), "FRESH", 6),
        (timedelta(days=7, minutes=1), "WARNING", 7),
        (timedelta(days=29, hours=23), "WARNING", 29),
        (timedelta(days=30, minutes=1), "CRITICAL", 30),
    ],
)
def test_freshness_thresholds_through_the_api(
    alice: User, age: timedelta, status: str, age_days: int
) -> None:
    account_id = alice.account()
    at = datetime.now(UTC) - age
    response = alice.snapshot(
        account_id,
        boundary_mode="AS_OF_TIMESTAMP",
        snapshot_date=str(at.astimezone(KOLKATA).date()),
        snapshot_time_at=iso(at),
    )
    assert response.status_code == 201, response.text
    account = alice.get(f"/accounts/{account_id}").json()
    assert (account["freshness_status"], account["snapshot_age_days"]) == (status, age_days)


def test_missing_freshness_without_snapshots(alice: User) -> None:
    account_id = alice.account()
    account = alice.get(f"/accounts/{account_id}").json()
    assert (account["freshness_status"], account["snapshot_age_days"]) == ("MISSING", None)


def test_snapshot_list_limit(alice: User) -> None:
    account_id = alice.account()
    for day in range(1, 4):
        alice.snapshot(account_id, snapshot_date=f"2026-01-0{day}")
    listed = alice.get(f"/accounts/{account_id}/snapshots", params={"limit": 2}).json()
    assert [s["snapshot_date"] for s in listed] == ["2026-01-03", "2026-01-02"]
    assert_error(
        alice.get(f"/accounts/{account_id}/snapshots", params={"limit": 0}), 422, "VALIDATION_ERROR"
    )
