"""Savings goals, EARMARK allocations, CSV import and the void-reopen fix end to end (M6).

JWT -> fde_api_role -> SET LOCAL ROLE fde_rls_user -> RLS, on PostgreSQL 16.
"""

from __future__ import annotations

import hashlib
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

NOW = datetime(2026, 3, 15, 6, 0, tzinfo=UTC)  # d0 = 2026-03-15 in Asia/Kolkata

STATEMENT = (
    "Txn Date,Narration,Withdrawal,Deposit,Category\n"
    '01/03/2026,UPI/Swiggy,"1,250.50",,Food\n'
    '02/03/2026,NEFT Salary,,"1,25,000.00",Salary\n'
    "03/03/2026,Chai,20,,\n"
    "03/03/2026,Chai,20,,\n"
    "31/02/2026,Broken date,10,,\n"
)


@pytest.fixture(scope="module")
def key() -> SigningKey:
    return rsa_signing_key("it-m6-savings-imports")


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

    def get(self, path: str, **kwargs: Any) -> Any:
        return self.request("GET", path, **kwargs)

    def post(self, path: str, body: Any = None) -> Any:
        return self.request("POST", path, body)

    def patch(self, path: str, body: Any) -> Any:
        return self.request("PATCH", path, body)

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

    def goal(self, name: str = "Emergency fund", **body: Any) -> Any:
        return self.post("/savings-goals", {"name": name, "target_amount_inr": "100000.00", **body})

    def allocate(self, goal_id: str, **body: Any) -> Any:
        payload: dict[str, Any] = {"allocation_date": "2026-04-01", "amount_inr": "10000.00"}
        payload.update(body)
        return self.post(f"/savings-goals/{goal_id}/allocations", payload)

    def preview(
        self,
        account_id: str,
        content: bytes | str = STATEMENT,
        *,
        filename: str = "march.csv",
        content_type: str = "text/csv",
    ) -> Any:
        data = content.encode("utf-8") if isinstance(content, str) else content
        return self._client.post(
            "/api/v1/imports/csv/preview",
            params={"account_id": account_id, "filename": filename},
            content=data,
            headers={**self.headers, "Content-Type": content_type},
        )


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


def count(admin_conn: Connection, table: str, user_id: str) -> int:
    rows = admin_rows(
        admin_conn,
        f"SELECT count(*) AS n FROM app.{table} WHERE user_id = :u",  # noqa: S608
        u=user_id,
    )
    return int(rows[0].n)


# --- Milestone 5 open item 10: voiding reopens the occurrence --------------------------------


def test_voiding_a_matched_transaction_reopens_its_occurrence(
    alice: User, admin_conn: Connection
) -> None:
    account = alice.account()
    occurrence = alice.post(
        "/occurrences",
        {
            "account_id": account,
            "title": "Rent",
            "occurrence_type": "EXPENSE",
            "expected_date": "2026-03-01",
            "expected_amount_inr": "25000.00",
        },
    ).json()["id"]
    other = alice.post(
        "/occurrences",
        {
            "account_id": account,
            "title": "Gym",
            "occurrence_type": "EXPENSE",
            "expected_date": "2026-03-02",
            "expected_amount_inr": "1500.00",
        },
    ).json()["id"]
    txn = alice.txn(account, amount_inr="25000.00", merchant_or_title="Rent")
    gym = alice.txn(account, amount_inr="1500.00", merchant_or_title="Gym")
    unrelated = alice.txn(account, amount_inr="5.00")
    settled = alice.post(
        f"/occurrences/{occurrence}/settle-with-transaction", {"transaction_id": txn}
    )
    assert settled.json()["status"] == "SETTLED_WITH_TXN"
    alice.post(f"/occurrences/{other}/settle-with-transaction", {"transaction_id": gym})

    # Voiding an unmatched transaction changes no occurrence.
    assert alice.post(f"/transactions/{unrelated}/void").status_code == 200
    assert alice.get(f"/occurrences/{occurrence}").json()["status"] == "SETTLED_WITH_TXN"

    voided = alice.post(f"/transactions/{txn}/void", {"void_reason": "bank reversal"})
    assert voided.status_code == 200, voided.text
    assert voided.json()["status"] == "VOIDED"

    reopened = alice.get(f"/occurrences/{occurrence}").json()
    assert reopened["status"] == "PENDING"
    assert reopened["is_overdue"] is True  # expected 2026-03-01, today 2026-03-15
    row = admin_rows(
        admin_conn,
        "SELECT status, matched_transaction_id, settled_date, settled_amount_inr, "
        "settlement_timezone, settled_at, settlement_note FROM app.scheduled_occurrences "
        "WHERE id = :id",
        id=occurrence,
    )[0]
    assert tuple(row) == ("PENDING", None, None, None, None, None, None)
    # Only the occurrence settled by the voided transaction was reopened.
    assert alice.get(f"/occurrences/{other}").json()["status"] == "SETTLED_WITH_TXN"
    # The reopened occurrence can be settled again by another transaction.
    replacement = alice.txn(account, amount_inr="25000.00", merchant_or_title="Rent")
    again = alice.post(
        f"/occurrences/{occurrence}/settle-with-transaction", {"transaction_id": replacement}
    )
    assert again.status_code == 200, again.text
    # A second void of the same transaction is still 409 and changes nothing.
    assert_error(alice.post(f"/transactions/{txn}/void"), 409, "TRANSACTION_ALREADY_VOIDED")
    assert alice.get(f"/occurrences/{occurrence}").json()["status"] == "SETTLED_WITH_TXN"


def test_voiding_leaves_manual_settlements_alone(alice: User) -> None:
    account = alice.account()
    occurrence = alice.post(
        "/occurrences",
        {
            "account_id": account,
            "title": "Maid",
            "occurrence_type": "EXPENSE",
            "expected_date": "2026-03-01",
            "expected_amount_inr": "3000.00",
        },
    ).json()["id"]
    manual = alice.post(
        f"/occurrences/{occurrence}/settle-manual",
        {"settled_date": "2026-03-01", "settled_amount_inr": "3000.00"},
    )
    assert manual.status_code == 200, manual.text
    txn = alice.txn(account, amount_inr="3000.00", merchant_or_title="Maid")
    assert alice.post(f"/transactions/{txn}/void").status_code == 200
    assert alice.get(f"/occurrences/{occurrence}").json()["status"] == "SETTLED_MANUAL_NO_TXN"


# --- savings goals ---------------------------------------------------------------------------


def test_goal_create_list_get_and_name_conflicts(alice: User, bob: User) -> None:
    account = alice.account()
    created = alice.goal(
        "  Emergency fund ",
        target_date="2026-12-31",
        dedicated_account_id=account,
        note="6 months",
    )
    assert created.status_code == 201, created.text
    goal = created.json()
    assert (goal["name"], goal["target_amount_inr"], goal["target_date"]) == (
        "Emergency fund",
        "100000.00",
        "2026-12-31",
    )
    assert (goal["dedicated_account_id"], goal["is_archived"], goal["note"]) == (
        account,
        False,
        "6 months",
    )
    assert (
        goal["planned_total_inr"],
        goal["completed_total_inr"],
        goal["earmarked_total_inr"],
        goal["progress_pct"],
    ) == ("0.00", "0.00", "0.00", "0.00")
    assert goal["created_at"].endswith("Z")

    assert_error(alice.goal("EMERGENCY FUND"), 409, "GOAL_NAME_CONFLICT")
    assert bob.goal("Emergency fund").status_code == 201  # names are per user

    car = alice.goal("Car").json()["id"]
    assert alice.patch(f"/savings-goals/{car}", {"is_archived": True}).status_code == 200
    # An archived goal frees its name; unarchiving into a clash is refused.
    second_car = alice.goal("car")
    assert second_car.status_code == 201
    assert_error(
        alice.patch(f"/savings-goals/{car}", {"is_archived": False}), 409, "GOAL_NAME_CONFLICT"
    )
    assert_error(
        alice.patch(f"/savings-goals/{second_car.json()['id']}", {"name": "emergency FUND"}),
        409,
        "GOAL_NAME_CONFLICT",
    )

    names = [g["name"] for g in alice.get("/savings-goals").json()]
    assert names == ["car", "Emergency fund"]
    with_archived = alice.get("/savings-goals", params={"include_archived": "true"}).json()
    assert [(g["name"], g["is_archived"]) for g in with_archived] == [
        ("car", False),
        ("Emergency fund", False),
        ("Car", True),
    ]
    assert alice.get(f"/savings-goals/{goal['id']}").json() == goal


def test_goal_validation_and_accounts(alice: User, bob: User) -> None:
    archived = alice.account("Old")
    assert alice.request("PATCH", f"/accounts/{archived}", {"is_archived": True}).status_code == 200
    bobs = bob.account()
    assert_error(alice.goal(dedicated_account_id=archived), 409, "ACCOUNT_ARCHIVED")
    assert_error(alice.goal(dedicated_account_id=bobs), 404, "NOT_FOUND")
    assert_error(alice.goal(dedicated_account_id=str(uuid.uuid4())), 404, "NOT_FOUND")
    for body in (
        {"name": "x", "target_amount_inr": 100.5},
        {"name": "x", "target_amount_inr": "0"},
        {"name": "", "target_amount_inr": "1.00"},
        {"name": "x", "target_amount_inr": "1.00", "allocation_mode": "EARMARK"},
    ):
        assert_error(alice.post("/savings-goals", body), 422, "VALIDATION_ERROR")
    goal = alice.goal().json()["id"]
    assert_error(alice.patch(f"/savings-goals/{goal}", {}), 422, "VALIDATION_ERROR")
    assert_error(alice.patch(f"/savings-goals/{goal}", {"name": None}), 422, "VALIDATION_ERROR")
    assert_error(
        alice.patch(f"/savings-goals/{goal}", {"dedicated_account_id": archived}),
        409,
        "ACCOUNT_ARCHIVED",
    )
    active = alice.account("Active")
    patched = alice.patch(
        f"/savings-goals/{goal}",
        {
            "name": "Rainy day",
            "target_amount_inr": "50000",
            "target_date": "2027-06-30",
            "dedicated_account_id": active,
            "note": "  ",
        },
    ).json()
    assert (patched["name"], patched["target_amount_inr"], patched["note"]) == (
        "Rainy day",
        "50000.00",
        None,
    )
    cleared = alice.patch(
        f"/savings-goals/{goal}", {"target_date": None, "dedicated_account_id": None}
    ).json()
    assert (cleared["target_date"], cleared["dedicated_account_id"]) == (None, None)


def test_allocations_totals_and_status_toggles(alice: User) -> None:
    source = alice.account()
    goal = alice.goal(target_amount_inr="30000.00").json()["id"]
    first = alice.allocate(goal, allocation_date="2026-05-01", amount_inr="10000.00").json()
    second = alice.allocate(
        goal, allocation_date="2026-04-01", amount_inr="5000.50", source_account_id=source
    )
    assert second.status_code == 201, second.text
    second_body = second.json()
    assert (
        second_body["allocation_mode"],
        second_body["status"],
        second_body["amount_inr"],
        second_body["source_account_id"],
    ) == ("EARMARK", "PLANNED", "5000.50", source)
    third = alice.allocate(goal, allocation_date="2026-04-01", amount_inr="1.00").json()

    listed = alice.get(f"/savings-goals/{goal}/allocations").json()
    expected_order = sorted(
        [first, second_body, third], key=lambda a: (a["allocation_date"], a["id"])
    )
    assert [a["id"] for a in listed] == [a["id"] for a in expected_order]

    def totals() -> tuple[str, str, str, str]:
        body = alice.get(f"/savings-goals/{goal}").json()
        return (
            body["planned_total_inr"],
            body["completed_total_inr"],
            body["earmarked_total_inr"],
            body["progress_pct"],
        )

    assert totals() == ("15001.50", "0.00", "15001.50", "50.01")
    done = alice.patch(f"/savings-allocations/{first['id']}", {"status": "COMPLETED"})
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "COMPLETED"
    assert totals() == ("5001.50", "10000.00", "15001.50", "50.01")
    alice.patch(f"/savings-allocations/{third['id']}", {"status": "SKIPPED"})
    assert totals() == ("5000.50", "10000.00", "15000.50", "50.00")
    alice.patch(f"/savings-allocations/{third['id']}", {"status": "PLANNED"})
    alice.patch(f"/savings-allocations/{second_body['id']}", {"amount_inr": "25000.00"})
    assert totals() == ("25001.00", "10000.00", "35001.00", "116.67")  # not capped

    edited = alice.patch(
        f"/savings-allocations/{second_body['id']}",
        {"allocation_date": "2026-06-01", "source_account_id": None, "note": "bonus"},
    ).json()
    assert (edited["allocation_date"], edited["source_account_id"], edited["note"]) == (
        "2026-06-01",
        None,
        "bonus",
    )


def test_allocation_rules(alice: User, bob: User) -> None:
    archived_account = alice.account("Old")
    alice.request("PATCH", f"/accounts/{archived_account}", {"is_archived": True})
    goal = alice.goal().json()["id"]
    allocation = alice.allocate(goal).json()["id"]
    assert_error(alice.allocate(goal, source_account_id=archived_account), 409, "ACCOUNT_ARCHIVED")
    assert_error(alice.allocate(goal, source_account_id=bob.account()), 404, "NOT_FOUND")
    assert_error(alice.allocate(goal, allocation_mode="SWEEP"), 422, "VALIDATION_ERROR")
    assert_error(alice.allocate(goal, amount_inr="0.00"), 422, "VALIDATION_ERROR")
    assert_error(alice.allocate(str(uuid.uuid4())), 404, "NOT_FOUND")
    assert_error(alice.allocate("not-a-uuid"), 404, "NOT_FOUND")
    assert_error(
        alice.patch(f"/savings-allocations/{allocation}", {"status": "DONE"}),
        422,
        "VALIDATION_ERROR",
    )
    assert_error(
        alice.patch(f"/savings-allocations/{allocation}", {"source_account_id": archived_account}),
        409,
        "ACCOUNT_ARCHIVED",
    )

    # An archived goal is frozen, but its allocations stay readable.
    assert alice.patch(f"/savings-goals/{goal}", {"is_archived": True}).status_code == 200
    assert_error(alice.allocate(goal), 409, "GOAL_ARCHIVED")
    assert_error(
        alice.patch(f"/savings-allocations/{allocation}", {"status": "COMPLETED"}),
        409,
        "GOAL_ARCHIVED",
    )
    assert len(alice.get(f"/savings-goals/{goal}/allocations").json()) == 1


def test_savings_cross_user_ids_are_not_found(alice: User, bob: User) -> None:
    goal = alice.goal().json()["id"]
    allocation = alice.allocate(goal).json()["id"]
    for method, path, body in (
        ("GET", f"/savings-goals/{goal}", None),
        ("PATCH", f"/savings-goals/{goal}", {"name": "Mine now"}),
        (
            "POST",
            f"/savings-goals/{goal}/allocations",
            {"allocation_date": "2026-04-01", "amount_inr": "1.00"},
        ),
        ("GET", f"/savings-goals/{goal}/allocations", None),
        ("PATCH", f"/savings-allocations/{allocation}", {"status": "SKIPPED"}),
    ):
        assert_error(bob.request(method, path, body), 404, "NOT_FOUND")
    assert bob.get("/savings-goals", params={"include_archived": "true"}).json() == []
    assert alice.get(f"/savings-goals/{goal}").json()["name"] == "Emergency fund"
    assert alice.get(f"/savings-goals/{goal}/allocations").json()[0]["status"] == "PLANNED"


# --- CSV import: preview ---------------------------------------------------------------------


def test_preview_classifies_and_stores_every_row(alice: User, admin_conn: Connection) -> None:
    account = alice.account()
    food = alice.category("Food")
    salary = alice.category("Salary", "INCOME")
    existing = alice.txn(
        account, amount_inr="1250.50", txn_date="2026-03-01", merchant_or_title="upi/swiggy"
    )

    response = alice.preview(account, "\ufeff" + STATEMENT)
    assert response.status_code == 201, response.text
    batch = response.json()
    assert (batch["status"], batch["filename"], batch["account_id"], batch["committed_at"]) == (
        "PREVIEWED",
        "march.csv",
        account,
        None,
    )
    assert batch["file_sha256"] == hashlib.sha256(("\ufeff" + STATEMENT).encode()).hexdigest()
    assert (
        batch["total_rows"],
        batch["valid_rows"],
        batch["duplicate_rows"],
        batch["error_rows"],
        batch["imported_rows"],
    ) == (5, 3, 1, 1, 0)
    rows = batch["rows"]
    assert [(r["row_number"], r["status"]) for r in rows] == [
        (1, "DUPLICATE"),  # matches the existing transaction (title compared case-folded)
        (2, "VALID"),
        (3, "VALID"),
        (4, "VALID"),  # the same-day twin is a separate row
        (5, "ERROR"),
    ]
    assert rows[0]["error_message"] == "Matches an existing transaction on this account."
    assert (rows[0]["parsed_amount_inr"], rows[0]["parsed_category_id"]) == ("1250.50", food)
    assert (rows[1]["parsed_txn_type"], rows[1]["parsed_amount_inr"]) == ("INCOME", "125000.00")
    assert rows[1]["parsed_category_id"] == salary
    assert rows[2]["row_fingerprint"] != rows[3]["row_fingerprint"]
    assert rows[4]["error_message"] == "Date '31/02/2026' is not a real calendar date."
    assert all(r["created_transaction_id"] is None for r in rows)
    assert count(admin_conn, "csv_import_rows", alice.id) == 5
    # Preview never creates transactions.
    assert [t["id"] for t in alice.get("/transactions").json()] == [existing]

    detail = alice.get(f"/imports/csv/{batch['id']}").json()
    assert detail == batch


def test_preview_refusals_store_nothing(alice: User, bob: User, admin_conn: Connection) -> None:
    account = alice.account()
    archived = alice.account("Old")
    alice.request("PATCH", f"/accounts/{archived}", {"is_archived": True})
    assert_error(alice.preview(archived), 409, "ACCOUNT_ARCHIVED")
    assert_error(alice.preview(bob.account()), 404, "NOT_FOUND")
    assert_error(alice.preview(str(uuid.uuid4())), 404, "NOT_FOUND")
    assert_error(alice.preview("nope"), 422, "VALIDATION_ERROR")
    assert_error(alice.preview(account, filename=""), 422, "VALIDATION_ERROR")
    assert_error(alice.preview(account, filename="   "), 422, "VALIDATION_ERROR")
    assert_error(alice.preview(account, filename="x" * 256), 422, "VALIDATION_ERROR")
    assert_error(
        alice.preview(account, content_type="application/json"), 415, "UNSUPPORTED_MEDIA_TYPE"
    )
    assert_error(
        alice.preview(account, content_type="multipart/form-data"), 415, "UNSUPPORTED_MEDIA_TYPE"
    )
    assert_error(
        alice.preview(account, b"Date,Title,Amount\n2026-03-01,Caf\xe9,-1\n"),
        422,
        "CSV_INVALID_ENCODING",
    )
    assert_error(alice.preview(account, "When,What\n1,2\n"), 422, "CSV_HEADER_NOT_RECOGNIZED")
    assert_error(alice.preview(account, "Date,Title,Amount\n"), 422, "CSV_NO_DATA_ROWS")
    assert_error(alice.preview(account, b""), 422, "CSV_NO_DATA_ROWS")
    assert_error(
        alice.preview(account, 'Date,Title,Amount\n2026-03-01,"x,1\n'), 422, "CSV_MALFORMED"
    )
    too_many = "Date,Title,Amount\n" + "2026-03-01,Tea,-1\n" * 2001
    assert_error(alice.preview(account, too_many), 422, "CSV_TOO_MANY_ROWS")
    too_big = b"Date,Title,Amount\n" + b"\n" * (2 * 1024 * 1024)
    assert_error(alice.preview(account, too_big), 413, "CSV_FILE_TOO_LARGE")
    # charset parameters are fine
    assert alice.preview(account, content_type="text/csv; charset=utf-8").status_code == 201
    assert count(admin_conn, "csv_import_batches", alice.id) == 1


def test_preview_accepts_exactly_the_limits(alice: User) -> None:
    account = alice.account()
    header = "Date,Title,Amount\n"
    at_rows = alice.preview(account, header + "2026-03-01,Tea,-1\n" * 2000)
    assert at_rows.status_code == 201, at_rows.text
    assert at_rows.json()["total_rows"] == 2000
    payload = (header + "2026-03-01,Tea,-1\n").encode()
    exact = payload + b"\n" * (2 * 1024 * 1024 - len(payload))
    assert alice.preview(account, exact).status_code == 201


# --- CSV import: commit ----------------------------------------------------------------------


def test_commit_imports_valid_rows_atomically(alice: User, admin_conn: Connection) -> None:
    account = alice.account()
    food = alice.category("Food")
    batch = alice.preview(account).json()
    rows = batch["rows"]
    skip = rows[3]["id"]  # the second "Chai" twin

    committed = alice.post(f"/imports/csv/{batch['id']}/commit", {"skip_row_ids": [skip]})
    assert committed.status_code == 200, committed.text
    body = committed.json()
    assert body["status"] == "COMMITTED"
    assert body["committed_at"].endswith("Z")
    assert (
        body["valid_rows"],
        body["duplicate_rows"],
        body["error_rows"],
        body["imported_rows"],
    ) == (
        4,
        0,
        1,
        3,
    )
    assert [r["status"] for r in body["rows"]] == [
        "IMPORTED",
        "IMPORTED",
        "IMPORTED",
        "SKIPPED",
        "ERROR",
    ]

    txns = {t["id"]: t for t in alice.get("/transactions").json()}
    created = [r["created_transaction_id"] for r in body["rows"][:3]]
    assert set(created) == set(txns)
    first = txns[created[0]]
    assert (
        first["txn_type"],
        first["direction"],
        first["amount_inr"],
        first["txn_date"],
        first["merchant_or_title"],
        first["category_id"],
        first["status"],
        first["import_batch_id"],
    ) == ("EXPENSE", "DEBIT", "1250.50", "2026-03-01", "UPI/Swiggy", food, "POSTED", batch["id"])
    salary = txns[created[1]]
    assert (salary["txn_type"], salary["direction"], salary["category_id"]) == (
        "INCOME",
        "CREDIT",
        None,
    )
    assert all(t["import_batch_id"] == batch["id"] for t in txns.values())

    # A second commit is refused and changes nothing.
    assert_error(
        alice.post(f"/imports/csv/{batch['id']}/commit"), 409, "IMPORT_BATCH_ALREADY_COMMITTED"
    )
    assert count(admin_conn, "transactions", alice.id) == 3

    # Re-uploading the same file finds the imported rows; the skipped twin is still new.
    again = alice.preview(account).json()
    assert [r["status"] for r in again["rows"]] == [
        "DUPLICATE",
        "DUPLICATE",
        "DUPLICATE",
        "VALID",
        "ERROR",
    ]
    listed = alice.get("/imports/csv").json()
    assert [b["id"] for b in listed] == [again["id"], batch["id"]]  # newest first
    assert "rows" not in listed[0]


def test_commit_rechecks_duplicates_and_reimport_after_void(
    alice: User, admin_conn: Connection
) -> None:
    account = alice.account()
    simple = "date,title,amount\n2026-03-05,Chai,-20\n2026-03-06,Lunch,-150\n"
    first = alice.preview(account, simple).json()
    second = alice.preview(account, simple).json()  # previewed before the first commit
    assert [r["status"] for r in second["rows"]] == ["VALID", "VALID"]

    assert alice.post(f"/imports/csv/{first['id']}/commit").status_code == 200
    # Both rows are duplicates by now: nothing is left to import, and nothing changed.
    assert_error(alice.post(f"/imports/csv/{second['id']}/commit"), 422, "NO_IMPORTABLE_ROWS")
    unchanged = alice.get(f"/imports/csv/{second['id']}").json()
    assert (unchanged["status"], [r["status"] for r in unchanged["rows"]]) == (
        "PREVIEWED",
        ["VALID", "VALID"],
    )
    assert count(admin_conn, "transactions", alice.id) == 2

    # Void one imported transaction: that row is importable again.
    chai = alice.get(f"/imports/csv/{first['id']}").json()["rows"][0]["created_transaction_id"]
    assert alice.post(f"/transactions/{chai}/void").status_code == 200
    committed = alice.post(f"/imports/csv/{second['id']}/commit").json()
    assert [r["status"] for r in committed["rows"]] == ["IMPORTED", "DUPLICATE"]
    assert (
        committed["rows"][1]["error_message"] == "Matches an existing transaction on this account."
    )
    assert (committed["valid_rows"], committed["duplicate_rows"], committed["imported_rows"]) == (
        1,
        1,
        1,
    )


def test_commit_refusals_change_nothing(alice: User, bob: User, admin_conn: Connection) -> None:
    account = alice.account()
    batch = alice.preview(account).json()
    valid_ids = [r["id"] for r in batch["rows"] if r["status"] == "VALID"]
    commit = f"/imports/csv/{batch['id']}/commit"

    assert_error(alice.post(commit, {"skip_row_ids": valid_ids}), 422, "NO_IMPORTABLE_ROWS")
    assert_error(
        alice.post(commit, {"skip_row_ids": [str(uuid.uuid4())]}), 422, "IMPORT_ROW_NOT_IN_BATCH"
    )
    other_batch = alice.preview(account).json()
    assert_error(
        alice.post(commit, {"skip_row_ids": [other_batch["rows"][0]["id"]]}),
        422,
        "IMPORT_ROW_NOT_IN_BATCH",
    )
    assert_error(alice.post(commit, {"skip_row_ids": ["x"]}), 422, "VALIDATION_ERROR")
    assert_error(alice.post(commit, {"skip": []}), 422, "VALIDATION_ERROR")
    assert_error(bob.post(commit), 404, "NOT_FOUND")
    assert_error(alice.post(f"/imports/csv/{uuid.uuid4()}/commit"), 404, "NOT_FOUND")
    assert_error(alice.post("/imports/csv/nope/commit"), 404, "NOT_FOUND")

    assert alice.request("PATCH", f"/accounts/{account}", {"is_archived": True}).status_code == 200
    assert_error(alice.post(commit), 409, "ACCOUNT_ARCHIVED")

    after = alice.get(f"/imports/csv/{batch['id']}").json()
    assert after["status"] == "PREVIEWED"
    assert [r["status"] for r in after["rows"]] == [r["status"] for r in batch["rows"]]
    assert count(admin_conn, "transactions", alice.id) == 0
    assert alice.request("PATCH", f"/accounts/{account}", {"is_archived": False}).status_code == 200
    assert alice.post(commit).json()["imported_rows"] == 4


def test_commit_drops_a_category_archived_since_preview(alice: User) -> None:
    account = alice.account()
    food = alice.category("Food")
    batch = alice.preview(
        account, "date,title,amount,category\n2026-03-01,Lunch,-150,food\n"
    ).json()
    assert batch["rows"][0]["parsed_category_id"] == food
    assert alice.request("PATCH", f"/categories/{food}", {"is_archived": True}).status_code == 200
    committed = alice.post(f"/imports/csv/{batch['id']}/commit").json()
    txn = alice.get(f"/transactions/{committed['rows'][0]['created_transaction_id']}").json()
    assert txn["category_id"] is None


def test_import_cross_user_ids_are_not_found(alice: User, bob: User) -> None:
    batch = alice.preview(alice.account()).json()["id"]
    assert_error(bob.get(f"/imports/csv/{batch}"), 404, "NOT_FOUND")
    assert_error(bob.post(f"/imports/csv/{batch}/commit"), 404, "NOT_FOUND")
    assert bob.get("/imports/csv").json() == []
    assert alice.get(f"/imports/csv/{batch}").json()["status"] == "PREVIEWED"


# --- authentication and deletion lockout -----------------------------------------------------


def test_routes_need_a_token(client: TestClient) -> None:
    some = str(uuid.uuid4())
    for method, path in (
        ("POST", "/api/v1/savings-goals"),
        ("GET", "/api/v1/savings-goals"),
        ("GET", f"/api/v1/savings-goals/{some}"),
        ("PATCH", f"/api/v1/savings-goals/{some}"),
        ("POST", f"/api/v1/savings-goals/{some}/allocations"),
        ("GET", f"/api/v1/savings-goals/{some}/allocations"),
        ("PATCH", f"/api/v1/savings-allocations/{some}"),
        ("POST", f"/api/v1/imports/csv/preview?account_id={some}&filename=a.csv"),
        ("GET", "/api/v1/imports/csv"),
        ("GET", f"/api/v1/imports/csv/{some}"),
        ("POST", f"/api/v1/imports/csv/{some}/commit"),
    ):
        response = client.request(
            method, path, content=b"a,b\n", headers={"Content-Type": "text/csv"}
        )
        assert response.status_code == 401, (method, path)


def test_deletion_lockout_blocks_every_m6_route(alice: User, admin_conn: Connection) -> None:
    account = alice.account()
    goal = alice.goal().json()["id"]
    allocation = alice.allocate(goal).json()["id"]
    batch = alice.preview(account).json()["id"]

    admin_conn.rollback()
    admin_conn.execute(
        text("UPDATE app.user_profiles SET deletion_requested_at = now() WHERE user_id = :u"),
        {"u": alice.id},
    )
    admin_conn.commit()

    calls: list[tuple[str, str, Any]] = [
        ("POST", "/savings-goals", {"name": "x", "target_amount_inr": "1.00"}),
        ("GET", "/savings-goals", None),
        ("GET", f"/savings-goals/{goal}", None),
        ("PATCH", f"/savings-goals/{goal}", {"is_archived": True}),
        (
            "POST",
            f"/savings-goals/{goal}/allocations",
            {"allocation_date": "2026-04-01", "amount_inr": "1.00"},
        ),
        ("GET", f"/savings-goals/{goal}/allocations", None),
        ("PATCH", f"/savings-allocations/{allocation}", {"status": "COMPLETED"}),
        ("GET", "/imports/csv", None),
        ("GET", f"/imports/csv/{batch}", None),
        ("POST", f"/imports/csv/{batch}/commit", None),
    ]
    for method, path, body in calls:
        assert_error(alice.request(method, path, body), 403, "ACCOUNT_DELETION_IN_PROGRESS")
    # The preview is refused before its body is even read (an oversized file is still 403).
    assert_error(alice.preview(account), 403, "ACCOUNT_DELETION_IN_PROGRESS")
    assert_error(
        alice.preview(account, b"x" * (3 * 1024 * 1024)), 403, "ACCOUNT_DELETION_IN_PROGRESS"
    )

    assert count(admin_conn, "savings_goals", alice.id) == 1
    assert count(admin_conn, "csv_import_batches", alice.id) == 1
    assert count(admin_conn, "transactions", alice.id) == 0
    statuses = admin_rows(
        admin_conn,
        "SELECT g.is_archived, a.status FROM app.savings_goals g "
        "JOIN app.planned_savings_allocations a ON a.goal_id = g.id WHERE g.user_id = :u",
        u=alice.id,
    )
    assert [tuple(r) for r in statuses] == [(False, "PLANNED")]
