"""Idempotency keys and audit events end to end on PostgreSQL 16 (Milestone 10).

JWT -> fde_api_role -> SET LOCAL ROLE fde_rls_user -> RLS, exactly like
production. Contention, stale leases, expired keys and lost claims are set up
with the bootstrap superuser (it bypasses RLS but not the guard trigger).
The service clock is pinned to 2026-03-15 06:00 UTC (d0 = 2026-03-15 in
Asia/Kolkata); the database clock is real, so leases and expiry are real.
"""

from __future__ import annotations

import json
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
from app.services.transactions import TransactionService
from tests.conftest import make_settings
from tests.integration.conftest import connect
from tests.integration.helpers import bearer
from tests.jwt_factory import FakeJwksEndpoint, SigningKey, rsa_signing_key

pytestmark = pytest.mark.usefixtures("clean_profiles")

NOW = datetime(2026, 3, 15, 6, 0, tzinfo=UTC)
KEY_HEADER = "Idempotency-Key"
REPLAYED = "Idempotency-Replayed"
STATEMENT = (
    "Txn Date,Narration,Withdrawal,Deposit,Category\n"
    '01/03/2026,UPI/Swiggy secret-narration,"1,250.50",,Food\n'
    '02/03/2026,NEFT Salary,,"1,25,000.00",Salary\n'
    "03/03/2026,Chai,20,,\n"
)


@pytest.fixture(scope="module")
def key() -> SigningKey:
    return rsa_signing_key("it-m10-idempotency")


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

    def request(
        self,
        method: str,
        path: str,
        body: Any = None,
        *,
        idem: str | None = None,
        headers: dict[str, str] | None = None,
        **kwargs: Any,
    ) -> Any:
        extra = {KEY_HEADER: idem} if idem is not None else {}
        return self._client.request(
            method,
            f"/api/v1{path}",
            headers={**self.headers, **extra, **(headers or {})},
            json=body,
            **kwargs,
        )

    def ok(self, method: str, path: str, body: Any = None, status: int = 200, **kw: Any) -> Any:
        response = self.request(method, path, body, **kw)
        assert response.status_code == status, response.text
        return response.json()

    def account(self, name: str = "Bank", account_type: str = "BANK_SAVINGS") -> str:
        body = {"name": name, "account_type": account_type}
        return str(self.ok("POST", "/accounts", body, 201)["id"])

    def events(self, **params: Any) -> Any:
        response = self.request("GET", "/audit-events", params=params)
        assert response.status_code == 200, response.text
        return response.json()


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


def expense(account_id: str, amount: str = "250.00", **extra: Any) -> dict[str, Any]:
    return {
        "account_id": account_id,
        "txn_type": "EXPENSE",
        "amount_inr": amount,
        "txn_date": "2026-03-14",
        "merchant_or_title": "Shop",
        **extra,
    }


def count(admin_conn: Connection, table: str, user_id: str) -> int:
    admin_conn.rollback()
    statement = text(f"SELECT count(*) FROM app.{table} WHERE user_id = :u")  # noqa: S608
    value = int(admin_conn.execute(statement, {"u": user_id}).scalar_one())
    admin_conn.rollback()
    return value


def key_row(admin_conn: Connection, user_id: str, idem: str) -> Any:
    admin_conn.rollback()
    row = admin_conn.execute(
        text(
            "SELECT *, locked_until > now() AS lease_active, expires_at > now() AS live "
            "FROM app.idempotency_keys WHERE user_id = :u AND idempotency_key = :k"
        ),
        {"u": user_id, "k": idem},
    ).one_or_none()
    admin_conn.rollback()
    return row


def admin_exec(admin_conn: Connection, sql: str, **params: Any) -> None:
    admin_conn.rollback()
    admin_conn.execute(text(sql), params)
    admin_conn.commit()


# --- the header -------------------------------------------------------------------------------


def test_without_the_header_nothing_changes(alice: User, admin_conn: Connection) -> None:
    account = alice.account()
    first = alice.request("POST", "/transactions", expense(account))
    second = alice.request("POST", "/transactions", expense(account))
    assert (first.status_code, second.status_code) == (201, 201)
    assert REPLAYED not in first.headers
    assert first.json()["id"] != second.json()["id"]
    assert count(admin_conn, "transactions", alice.id) == 2
    assert count(admin_conn, "idempotency_keys", alice.id) == 0


@pytest.mark.parametrize("bad", ["", "has space", "a" * 129, "tab\there", 'quote"ok"\x7f'])
def test_invalid_keys_are_rejected_before_any_write(
    alice: User, admin_conn: Connection, bad: str
) -> None:
    account = alice.account()
    response = alice._client.post(
        "/api/v1/transactions",
        headers={**alice.headers, KEY_HEADER: bad},
        json=expense(account),
    )
    assert_error(response, 422, "INVALID_IDEMPOTENCY_KEY")
    assert count(admin_conn, "transactions", alice.id) == 0
    assert count(admin_conn, "idempotency_keys", alice.id) == 0


@pytest.mark.parametrize("good", ["a", "k" * 128, "!~#$%&'()*+,-./:;<=>?@[]^_`{|}", "Ab9-uuid"])
def test_any_printable_ascii_key_up_to_128_is_accepted(alice: User, good: str) -> None:
    account = alice.account()
    alice.ok("POST", "/transactions", expense(account), 201, idem=good)


def test_deletion_lockout_comes_before_key_validation(alice: User, admin_conn: Connection) -> None:
    alice.account()
    admin_exec(
        admin_conn,
        "UPDATE app.user_profiles SET deletion_requested_at = now() WHERE user_id = :u",
        u=alice.id,
    )
    response = alice.request("POST", "/transactions", expense(str(uuid.uuid4())), idem="bad key")
    assert_error(response, 403, "ACCOUNT_DELETION_IN_PROGRESS")
    assert count(admin_conn, "idempotency_keys", alice.id) == 0


def test_first_ever_request_with_a_key_provisions_the_profile(
    alice: User, admin_conn: Connection
) -> None:
    # No earlier request: the profile is created (and committed) before the claim.
    scenario = {"title": "Phone", "purchase_amount_inr": "100.00", "target_date": "2026-03-20"}
    response = alice.request("POST", "/simulator/scenarios", scenario, idem="first")
    assert response.status_code == 201, response.text
    assert count(admin_conn, "user_profiles", alice.id) == 1
    assert key_row(admin_conn, alice.id, "first").status == "COMPLETED"


# --- exact replay -----------------------------------------------------------------------------


def test_same_key_and_body_replays_the_first_response(alice: User, admin_conn: Connection) -> None:
    account = alice.account()
    first = alice.request("POST", "/transactions", expense(account), idem="pay-1")
    assert first.status_code == 201, first.text
    assert REPLAYED not in first.headers
    second = alice.request("POST", "/transactions", expense(account), idem="pay-1")
    assert second.status_code == 201
    assert second.headers[REPLAYED] == "true"
    assert second.json() == first.json()
    assert count(admin_conn, "transactions", alice.id) == 1
    assert count(admin_conn, "audit_events", alice.id) == 1

    row = key_row(admin_conn, alice.id, "pay-1")
    assert (row.method, row.route_template, row.status) == (
        "POST",
        "/api/v1/transactions",
        "COMPLETED",
    )
    assert (row.response_status, row.response_body) == (201, first.json())
    assert row.live
    assert row.completed_at is not None
    assert len(row.request_hash) == 64


def test_body_key_order_and_number_spelling_do_not_change_the_hash(alice: User) -> None:
    account = alice.account()
    body = expense(account)
    alice.ok("POST", "/transactions", body, 201, idem="order")
    reordered = dict(reversed(list(body.items())))
    reordered["amount_inr"] = "250.0"  # the same amount, parsed and re-serialised as "250.00"
    response = alice.request("POST", "/transactions", reordered, idem="order")
    assert response.status_code == 201
    assert response.headers[REPLAYED] == "true"


def test_same_key_with_another_body_is_422(alice: User, admin_conn: Connection) -> None:
    account = alice.account()
    alice.ok("POST", "/transactions", expense(account), 201, idem="pay-2")
    response = alice.request("POST", "/transactions", expense(account, "999.00"), idem="pay-2")
    assert_error(response, 422, "IDEMPOTENCY_KEY_REUSED")
    assert count(admin_conn, "transactions", alice.id) == 1


def test_keys_are_scoped_to_route_and_user(alice: User, bob: User, admin_conn: Connection) -> None:
    a_cash, a_bank = alice.account("Cash", "CASH"), alice.account("Bank")
    alice.ok("POST", "/transactions", expense(a_bank), 201, idem="shared")
    transfer = {
        "from_account_id": a_bank,
        "to_account_id": a_cash,
        "amount_inr": "10.00",
        "transfer_date": "2026-03-14",
    }
    response = alice.request("POST", "/transfers", transfer, idem="shared")
    assert response.status_code == 201, response.text
    assert REPLAYED not in response.headers

    b_bank = bob.account()
    response = bob.request("POST", "/transactions", expense(b_bank), idem="shared")
    assert response.status_code == 201, response.text
    assert REPLAYED not in response.headers
    assert count(admin_conn, "transactions", bob.id) == 1
    assert count(admin_conn, "idempotency_keys", alice.id) == 2
    assert count(admin_conn, "idempotency_keys", bob.id) == 1


def test_void_replays_instead_of_failing_the_second_time(alice: User) -> None:
    account = alice.account()
    txn = alice.ok("POST", "/transactions", expense(account), 201)["id"]
    first = alice.request("POST", f"/transactions/{txn}/void", idem="void-1")
    assert first.status_code == 200, first.text
    # Same id, other spelling: the path parameter is canonicalised before hashing.
    second = alice.request("POST", f"/transactions/{txn.upper()}/void", idem="void-1")
    assert second.status_code == 200, second.text
    assert second.headers[REPLAYED] == "true"
    assert second.json() == first.json()
    # Without a key the repeat is the ordinary conflict.
    assert alice.request("POST", f"/transactions/{txn}/void").status_code == 409


# --- contention, leases, expiry, lost claims ---------------------------------------------------


def _failed_claim(alice: User, admin_conn: Connection, idem: str) -> tuple[str, Any]:
    """A request whose business write fails: its lease is released, the row stays IN_PROGRESS."""
    account = alice.account()
    missing = expense(str(uuid.uuid4()))
    response = alice.request("POST", "/transactions", missing, idem=idem)
    assert response.status_code in {404, 422}, response.text
    return account, key_row(admin_conn, alice.id, idem)


def test_business_failure_releases_the_lease(alice: User, admin_conn: Connection) -> None:
    account, row = _failed_claim(alice, admin_conn, "fail-1")
    assert row.status == "IN_PROGRESS"
    assert not row.lease_active
    assert (row.response_status, row.response_body, row.completed_at) == (None, None, None)
    assert count(admin_conn, "transactions", alice.id) == 0
    assert count(admin_conn, "audit_events", alice.id) == 0
    # A corrected retry with the same key re-claims at once (new hash, new token).
    response = alice.request("POST", "/transactions", expense(account), idem="fail-1")
    assert response.status_code == 201, response.text
    assert REPLAYED not in response.headers
    after = key_row(admin_conn, alice.id, "fail-1")
    assert after.status == "COMPLETED"
    assert after.claim_token != row.claim_token
    assert after.request_hash != row.request_hash


def test_active_lease_with_the_same_body_is_409(alice: User, admin_conn: Connection) -> None:
    account = alice.account()
    body = expense(account)
    # The business write fails inside T2 (an unknown category is a 404); the lease is released.
    failing = {**body, "category_id": str(uuid.uuid4())}
    response = alice.request("POST", "/transactions", failing, idem="busy-2")
    assert response.status_code == 404, response.text
    row = key_row(admin_conn, alice.id, "busy-2")
    admin_exec(
        admin_conn,
        "UPDATE app.idempotency_keys SET locked_until = now() + interval '60 seconds' "
        "WHERE id = :id",
        id=row.id,
    )
    assert_error(
        alice.request("POST", "/transactions", failing, idem="busy-2"), 409, "IDEMPOTENCY_CONFLICT"
    )
    assert_error(
        alice.request("POST", "/transactions", body, idem="busy-2"), 422, "IDEMPOTENCY_KEY_REUSED"
    )
    assert count(admin_conn, "transactions", alice.id) == 0


def test_stale_lease_is_reclaimed(alice: User, admin_conn: Connection) -> None:
    account = alice.account()
    failing = {**expense(account), "category_id": str(uuid.uuid4())}
    alice.request("POST", "/transactions", failing, idem="stale")
    row = key_row(admin_conn, alice.id, "stale")
    admin_exec(
        admin_conn,
        "UPDATE app.idempotency_keys SET locked_until = now() - interval '1 second' WHERE id = :id",
        id=row.id,
    )
    response = alice.request("POST", "/transactions", expense(account), idem="stale")
    assert response.status_code == 201, response.text
    after = key_row(admin_conn, alice.id, "stale")
    assert (after.status, after.claim_token != row.claim_token) == ("COMPLETED", True)


def test_expired_completed_key_is_reclaimed(alice: User, admin_conn: Connection) -> None:
    account = alice.account()
    admin_exec(
        admin_conn,
        "INSERT INTO app.idempotency_keys (user_id, method, route_template, idempotency_key, "
        "request_hash, claim_token, status, locked_until, expires_at, response_status, "
        "response_body, completed_at, created_at, updated_at) VALUES (:u, 'POST', "
        "'/api/v1/transactions', 'old', repeat('a', 64), gen_random_uuid(), 'COMPLETED', "
        "now() - interval '2 days', now() - interval '1 day', 201, '{\"id\": \"gone\"}', "
        "now() - interval '2 days', now() - interval '2 days', now() - interval '2 days')",
        u=alice.id,
    )
    response = alice.request("POST", "/transactions", expense(account), idem="old")
    assert response.status_code == 201, response.text
    assert REPLAYED not in response.headers
    after = key_row(admin_conn, alice.id, "old")
    assert after.live
    assert after.response_body == response.json()
    assert count(admin_conn, "transactions", alice.id) == 1


def test_real_nowait_contention_is_409(
    alice: User, admin_conn: Connection, db_env: dict[str, str]
) -> None:
    account = alice.account()
    first = alice.ok("POST", "/transactions", expense(account), 201, idem="locked")
    row = key_row(admin_conn, alice.id, "locked")
    for holder in connect(db_env["TEST_ADMIN_DATABASE_URL"]):
        holder.execute(
            text("SELECT 1 FROM app.idempotency_keys WHERE id = :id FOR UPDATE"), {"id": row.id}
        )
        response = alice.request("POST", "/transactions", expense(account), idem="locked")
        assert_error(response, 409, "IDEMPOTENCY_CONFLICT")
        holder.rollback()
    replay = alice.request("POST", "/transactions", expense(account), idem="locked")
    assert replay.headers[REPLAYED] == "true"
    assert replay.json() == first
    assert count(admin_conn, "transactions", alice.id) == 1


def test_lost_claim_rolls_back_the_business_write_and_its_audit_event(
    alice: User, admin_conn: Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    account = alice.account()
    real_create = TransactionService.create

    def create_then_lose_the_claim(self: TransactionService, *args: Any, **kwargs: Any) -> Any:
        created = real_create(self, *args, **kwargs)
        # Another request re-claims the key between the business write and the completion.
        admin_exec(
            admin_conn,
            "UPDATE app.idempotency_keys SET claim_token = gen_random_uuid() "
            "WHERE user_id = :u AND idempotency_key = 'lost'",
            u=alice.id,
        )
        return created

    monkeypatch.setattr(TransactionService, "create", create_then_lose_the_claim)
    response = alice.request("POST", "/transactions", expense(account), idem="lost")
    assert_error(response, 409, "IDEMPOTENCY_CLAIM_LOST")
    assert count(admin_conn, "transactions", alice.id) == 0
    assert count(admin_conn, "audit_events", alice.id) == 0
    assert key_row(admin_conn, alice.id, "lost").status == "IN_PROGRESS"


# --- every wired route ------------------------------------------------------------------------


def _replays(user: User, path: str, body: Any, status: int) -> Any:
    first = user.request("POST", path, body, idem=f"k-{path}")
    assert first.status_code == status, first.text
    again = user.request("POST", path, body, idem=f"k-{path}")
    assert (again.status_code, again.headers.get(REPLAYED)) == (status, "true"), again.text
    assert again.json() == first.json()
    return first.json()


def test_every_wired_route_replays(alice: User, admin_conn: Connection) -> None:
    bank, cash = alice.account("Bank"), alice.account("Cash", "CASH")
    _replays(
        alice,
        f"/accounts/{bank}/snapshots",
        {"balance_inr": "50000.00", "boundary_mode": "END_OF_DAY", "snapshot_date": "2026-03-01"},
        201,
    )
    txn = _replays(alice, "/transactions", expense(bank), 201)["id"]
    _replays(alice, f"/transactions/{txn}/void", None, 200)
    transfer = _replays(
        alice,
        "/transfers",
        {
            "from_account_id": bank,
            "to_account_id": cash,
            "amount_inr": "100.00",
            "transfer_date": "2026-03-14",
        },
        201,
    )["id"]
    _replays(alice, f"/transfers/{transfer}/void", None, 200)

    batch = alice._client.post(
        "/api/v1/imports/csv/preview",
        params={"account_id": bank, "filename": "march.csv"},
        content=STATEMENT.encode(),
        headers={**alice.headers, "Content-Type": "text/csv"},
    )
    assert batch.status_code == 201, batch.text
    _replays(alice, f"/imports/csv/{batch.json()['id']}/commit", None, 200)

    def occurrence(amount: str) -> str:
        body = {
            "account_id": bank,
            "title": "Rent",
            "occurrence_type": "EXPENSE",
            "expected_date": "2026-03-10",
            "expected_amount_inr": amount,
        }
        return str(alice.ok("POST", "/occurrences", body, 201)["id"])

    rent = alice.ok("POST", "/transactions", expense(bank, "900.00"), 201)["id"]
    _replays(
        alice,
        f"/occurrences/{occurrence('900.00')}/settle-with-transaction",
        {"transaction_id": rent},
        200,
    )
    _replays(
        alice,
        f"/occurrences/{occurrence('500.00')}/settle-manual",
        {"settled_date": "2026-03-11", "settled_amount_inr": "480.00"},
        200,
    )
    _replays(
        alice,
        "/simulator/scenarios",
        {"title": "Laptop", "purchase_amount_inr": "60000.00", "target_date": "2026-03-20"},
        201,
    )
    assert count(admin_conn, "idempotency_keys", alice.id) == 9


# --- audit events -----------------------------------------------------------------------------


def test_every_action_writes_one_sanitized_event(alice: User, admin_conn: Connection) -> None:
    bank, cash = alice.account("Bank"), alice.account("Cash", "CASH")
    secret_note = "my-private-note"
    alice.ok(
        "POST",
        f"/accounts/{bank}/snapshots",
        {
            "balance_inr": "50000.00",
            "boundary_mode": "END_OF_DAY",
            "snapshot_date": "2026-03-01",
            "note": secret_note,
        },
        201,
    )
    txn = alice.ok("POST", "/transactions", expense(bank, note=secret_note), 201, idem="t1")["id"]
    alice.ok("POST", f"/transactions/{txn}/void", {"void_reason": secret_note})
    transfer = alice.ok(
        "POST",
        "/transfers",
        {
            "from_account_id": bank,
            "to_account_id": cash,
            "amount_inr": "100.00",
            "transfer_date": "2026-03-14",
        },
        201,
    )["id"]
    alice.ok("POST", f"/transfers/{transfer}/void")
    batch = alice._client.post(
        "/api/v1/imports/csv/preview",
        params={"account_id": bank, "filename": "secret-file.csv"},
        content=STATEMENT.encode(),
        headers={**alice.headers, "Content-Type": "text/csv"},
    ).json()
    skip = [batch["rows"][0]["id"]]
    alice.ok("POST", f"/imports/csv/{batch['id']}/commit", {"skip_row_ids": skip})

    def occurrence() -> str:
        body = {
            "account_id": bank,
            "title": "Rent",
            "occurrence_type": "EXPENSE",
            "expected_date": "2026-03-10",
            "expected_amount_inr": "900.00",
        }
        return str(alice.ok("POST", "/occurrences", body, 201)["id"])

    rent = alice.ok("POST", "/transactions", expense(bank, "900.00"), 201)["id"]
    alice.ok(
        "POST", f"/occurrences/{occurrence()}/settle-with-transaction", {"transaction_id": rent}
    )
    alice.ok(
        "POST",
        f"/occurrences/{occurrence()}/settle-manual",
        {
            "settled_date": "2026-03-11",
            "settled_amount_inr": "880.00",
            "settlement_note": secret_note,
        },
    )
    alice.ok("POST", f"/occurrences/{occurrence()}/skip", {"settlement_note": secret_note})
    goal = alice.ok(
        "POST", "/savings-goals", {"name": "Secret goal", "target_amount_inr": "100000.00"}, 201
    )["id"]
    alice.ok(
        "POST",
        f"/savings-goals/{goal}/allocations",
        {"allocation_date": "2026-04-01", "amount_inr": "10000.00"},
        201,
    )
    alice.ok("PATCH", f"/savings-goals/{goal}", {"name": "Renamed"})  # not an archive
    alice.ok("PATCH", f"/savings-goals/{goal}", {"is_archived": True})
    alice.ok("PATCH", f"/savings-goals/{goal}", {"is_archived": True})  # already archived
    scenario = alice.ok(
        "POST",
        "/simulator/scenarios",
        {
            "title": "Secret laptop",
            "purchase_amount_inr": "60000.00",
            "target_date": "2026-03-20",
            "notes": secret_note,
        },
        201,
    )["id"]
    alice.ok("POST", f"/simulator/scenarios/{scenario}/archive")
    alice.ok("POST", f"/simulator/scenarios/{scenario}/archive")  # no second event

    page = alice.events(limit=100)
    types = [item["event_type"] for item in page["items"]]
    assert sorted(types) == sorted(
        [
            "snapshot.created",
            "transaction.created",
            "transaction.voided",
            "transfer.created",
            "transfer.voided",
            "csv_import.committed",
            "transaction.created",  # the rent payment
            "occurrence.settled_with_txn",
            "occurrence.settled_manual",
            "occurrence.skipped",
            "savings_goal.created",
            "savings_allocation.created",
            "savings_goal.archived",
            "purchase_scenario.created",
            "purchase_scenario.archived",
        ]
    )
    assert page["total_count"] == len(types) == 15
    by_type = {item["event_type"]: item for item in page["items"]}

    dumped = json.dumps(page)
    for secret in (
        secret_note,
        "Shop",
        "Swiggy",
        "secret-narration",
        "secret-file",
        "Secret",
        "Renamed",
        "Bearer",
    ):
        assert secret not in dumped
    for item in page["items"]:
        assert all(isinstance(v, str | int | bool) or v is None for v in item["metadata"].values())

    assert by_type["transaction.voided"]["metadata"] == {
        "account_id": bank,
        "txn_type": "EXPENSE",
        "amount_inr": "250.00",
        "txn_date": "2026-03-14",
        "status_to": "VOIDED",
    }
    created = [i for i in page["items"] if i["event_type"] == "transaction.created"]
    keyed = next(i for i in created if i["entity_id"] == txn)
    assert keyed["idempotency_key"] == "t1"
    assert keyed["entity_type"] == "transaction"
    assert keyed["metadata"]["amount_inr"] == "250.00"
    csv = by_type["csv_import.committed"]["metadata"]
    assert csv["account_id"] == bank
    assert (csv["total_rows"], csv["skipped_rows"]) == (3, 1)
    assert csv["imported_rows"] == 2
    assert by_type["occurrence.settled_with_txn"]["metadata"]["transaction_id"] == rent
    manual = by_type["occurrence.settled_manual"]["metadata"]
    assert (manual["settled_amount_inr"], manual["status_from"]) == ("880.00", "PENDING")
    assert by_type["occurrence.skipped"]["metadata"]["status_to"] == "SKIPPED"
    assert by_type["savings_goal.archived"]["metadata"] == {
        "is_archived_from": False,
        "is_archived_to": True,
    }
    assert by_type["purchase_scenario.created"]["metadata"]["emi_mode"] is None
    assert count(admin_conn, "audit_events", alice.id) == 15


def test_events_carry_the_request_id(alice: User) -> None:
    account = alice.account()
    long_id = "r" * 100
    alice.ok("POST", "/transactions", expense(account), 201, headers={"X-Request-ID": "req-abcdef"})
    alice.ok("POST", "/transactions", expense(account), 201, headers={"X-Request-ID": long_id})
    items = alice.events()["items"]
    assert [item["request_id"] for item in items] == ["r" * 64, "req-abcdef"]


def test_a_failed_action_writes_no_event(alice: User, admin_conn: Connection) -> None:
    account = alice.account()
    txn = alice.ok("POST", "/transactions", expense(account), 201)["id"]
    alice.ok("POST", f"/transactions/{txn}/void")
    assert alice.request("POST", f"/transactions/{txn}/void").status_code == 409
    assert alice.request("POST", "/transactions", expense(str(uuid.uuid4()))).status_code == 404
    assert count(admin_conn, "audit_events", alice.id) == 2


def test_newest_first_with_filters_and_paging(alice: User) -> None:
    bank, cash = alice.account("Bank"), alice.account("Cash", "CASH")
    ids = [alice.ok("POST", "/transactions", expense(bank), 201)["id"] for _ in range(3)]
    alice.ok(
        "POST",
        "/transfers",
        {
            "from_account_id": bank,
            "to_account_id": cash,
            "amount_inr": "1.00",
            "transfer_date": "2026-03-14",
        },
        201,
    )
    page = alice.events()
    assert (page["limit"], page["offset"], page["total_count"]) == (50, 0, 4)
    assert page["items"][0]["event_type"] == "transfer.created"
    assert [i["entity_id"] for i in page["items"][1:]] == ids[::-1]
    stamps = [(i["created_at"], i["id"]) for i in page["items"]]
    assert stamps == sorted(stamps, reverse=True)
    assert all(i["created_at"].endswith("Z") for i in page["items"])

    only = alice.events(event_type="transaction.created", limit=2, offset=1)
    assert (only["total_count"], only["limit"], only["offset"]) == (3, 2, 1)
    assert [i["entity_id"] for i in only["items"]] == [ids[1], ids[0]]
    assert alice.events(entity_type="transfer")["total_count"] == 1
    assert alice.events(entity_type="savings_goal") == {
        "items": [],
        "total_count": 0,
        "limit": 50,
        "offset": 0,
    }
    assert alice.events(offset=10)["items"] == []


@pytest.mark.parametrize(
    "params",
    [
        {"limit": 0},
        {"limit": 101},
        {"offset": -1},
        {"event_type": "transaction.deleted"},
        {"entity_type": "user"},
        {"unknown": "1"},
    ],
)
def test_invalid_query_is_422(alice: User, params: dict[str, Any]) -> None:
    assert_error(alice.request("GET", "/audit-events", params=params), 422, "VALIDATION_ERROR")


def test_events_are_isolated_per_user(alice: User, bob: User) -> None:
    account = alice.account()
    alice.ok("POST", "/transactions", expense(account), 201)
    assert alice.events()["total_count"] == 1
    assert bob.events() == {"items": [], "total_count": 0, "limit": 50, "offset": 0}


def test_auth_and_deletion_lockout(alice: User, client: TestClient, admin_conn: Connection) -> None:
    assert client.get("/api/v1/audit-events").status_code == 401
    alice.events()
    admin_exec(
        admin_conn,
        "UPDATE app.user_profiles SET deletion_requested_at = now() WHERE user_id = :u",
        u=alice.id,
    )
    assert_error(alice.request("GET", "/audit-events"), 403, "ACCOUNT_DELETION_IN_PROGRESS")
