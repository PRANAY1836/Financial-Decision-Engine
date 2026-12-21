"""Account deletion end to end on PostgreSQL 16 (Milestone 11; ADR-0009).

* API: JWT -> fde_api_role -> SET LOCAL ROLE fde_rls_user -> RLS, like production.
* Worker: ``AccountDeletionWorker`` on ``WORKER_DATABASE_URL`` (fde_deletion_worker)
  with a fake Supabase Auth admin client (no network).
* Operator: ``app.requeue_failed_deletion`` on ``OPERATOR_DATABASE_URL``.

Seeding and test-only clock manipulation use the bootstrap superuser. Backdating
a ``FAILED`` row (the trigger forbids FAILED -> FAILED) switches that one
superuser transaction to ``session_replication_role = replica``.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool

from app.core.config import normalize_database_url
from app.main import create_app
from app.workers.account_deletion import AccountDeletionWorker, AuthDeleteResult
from tests.conftest import make_settings
from tests.integration.conftest import connect
from tests.integration.helpers import INSERT_SNAPSHOT, bearer, snapshot_values, sqlstate
from tests.jwt_factory import FakeJwksEndpoint, SigningKey, rsa_signing_key

pytestmark = pytest.mark.usefixtures("clean_profiles")

ROUTINE_ERROR = "FDE05"
USER_TABLES = (
    "csv_import_rows",
    "snapshot_transaction_decisions",
    "scheduled_occurrences",
    "recurring_rules",
    "planned_savings_allocations",
    "savings_goals",
    "budgets",
    "transactions",
    "transfers",
    "csv_import_batches",
    "balance_snapshots",
    "purchase_scenarios",
    "idempotency_keys",
    "audit_events",
    "categories",
    "accounts",
    "user_profiles",
)
CONFIRM = {"confirm_phrase": "DELETE"}


# --- fakes and fixtures -----------------------------------------------------------------------


@dataclass
class FakeAuthAdmin:
    """Answers every delete with ``status`` (``None``: transport error) and records calls."""

    status: int | None = 204
    summary: str | None = None
    raises: bool = False
    calls: list[UUID] = field(default_factory=list)

    def delete_user(self, user_id: UUID) -> AuthDeleteResult:
        self.calls.append(user_id)
        if self.raises:
            raise ConnectionError("boom")
        return AuthDeleteResult(http_status=self.status, error_summary=self.summary)


@pytest.fixture(scope="module")
def key() -> SigningKey:
    return rsa_signing_key("it-m11-deletion")


@pytest.fixture
def app(db_env: dict[str, str], key: SigningKey) -> FastAPI:
    settings = make_settings(DATABASE_URL=db_env["DATABASE_URL"])
    return create_app(settings, jwks_fetcher=FakeJwksEndpoint(keys=[key]))


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


@pytest.fixture
def worker_engine(db_env: dict[str, str]) -> Iterator[Engine]:
    engine = create_engine(
        normalize_database_url(db_env["WORKER_DATABASE_URL"]), poolclass=NullPool
    )
    yield engine
    engine.dispose()


@pytest.fixture
def auth() -> FakeAuthAdmin:
    return FakeAuthAdmin()


@pytest.fixture
def worker(worker_engine: Engine, auth: FakeAuthAdmin) -> AccountDeletionWorker:
    return AccountDeletionWorker(worker_engine, auth, lease_seconds=60)


@pytest.fixture
def worker_conn(db_env: dict[str, str]) -> Iterator[Connection]:
    yield from connect(db_env["WORKER_DATABASE_URL"])


@pytest.fixture
def operator_conn(db_env: dict[str, str]) -> Iterator[Connection]:
    yield from connect(db_env["OPERATOR_DATABASE_URL"])


class User:
    def __init__(self, client: TestClient, key: SigningKey) -> None:
        self.id = str(uuid.uuid4())
        self._client = client
        self.headers = bearer(key, self.id)

    def request(self, method: str, path: str, body: Any = None, **kwargs: Any) -> Any:
        headers = {**self.headers, **kwargs.pop("headers", {})}
        return self._client.request(method, f"/api/v1{path}", headers=headers, json=body, **kwargs)

    def ok(self, method: str, path: str, body: Any = None, status: int = 200) -> Any:
        response = self.request(method, path, body)
        assert response.status_code == status, response.text
        return response.json()

    def request_deletion(self) -> dict[str, Any]:
        created: dict[str, Any] = self.ok("POST", "/me/deletion", CONFIRM, 202)["deletion_request"]
        return created

    def deletion(self) -> Any:
        return self.ok("GET", "/me/deletion")["deletion_request"]


@pytest.fixture
def alice(client: TestClient, key: SigningKey) -> User:
    return User(client, key)


@pytest.fixture
def bob(client: TestClient, key: SigningKey) -> User:
    return User(client, key)


def assert_error(response: Any, status: int, code: str) -> None:
    assert response.status_code == status, response.text
    assert response.json()["error"]["code"] == code


def request_row(admin_conn: Connection, user_id: str) -> Any:
    row = admin_conn.execute(
        text(
            "SELECT * FROM app.account_deletion_requests WHERE user_id = :u "
            "ORDER BY requested_at DESC LIMIT 1"
        ),
        {"u": user_id},
    ).one()
    admin_conn.rollback()
    return row


def make_due(admin_conn: Connection, user_id: str) -> None:
    """Test clock: the backoff has passed (same-status update, allowed by the trigger)."""
    admin_conn.execute(
        text(
            "UPDATE app.account_deletion_requests SET next_attempt_at = now() "
            "WHERE user_id = :u AND status IN ('PENDING_AUTH_DELETION', 'AUTH_DELETED')"
        ),
        {"u": user_id},
    )
    admin_conn.commit()


def backdate_failure(admin_conn: Connection, request_id: str, minutes: int = 6) -> None:
    """Test clock for FAILED rows (FAILED -> FAILED is forbidden, so bypass the trigger)."""
    admin_conn.execute(text("SET LOCAL session_replication_role = replica"))
    admin_conn.execute(
        text(
            "UPDATE app.account_deletion_requests "
            "SET failed_at = now() - make_interval(mins => :m) WHERE id = :id"
        ),
        {"m": minutes, "id": request_id},
    )
    admin_conn.commit()


# --- seeding: one row (or more) in every user-owned table ------------------------------------


def seed_everything(admin_conn: Connection, user_id: str) -> None:
    """Rows for ``user_id`` in all 17 user-owned tables, including a balanced transfer."""
    run = admin_conn.execute
    run(text("SELECT set_config('app.current_user_id', :u, true)"), {"u": user_id})
    run(
        text("INSERT INTO app.user_profiles (user_id) VALUES (:u) ON CONFLICT DO NOTHING"),
        {"u": user_id},
    )

    def scalar(sql: str, **params: Any) -> str:
        return str(run(text(sql), {"u": user_id, **params}).scalar_one())

    bank = scalar(
        "INSERT INTO app.accounts (user_id, name, account_type) "
        "VALUES (:u, 'Bank', 'BANK_SAVINGS') RETURNING id"
    )
    wallet = scalar(
        "INSERT INTO app.accounts (user_id, name, account_type) "
        "VALUES (:u, 'Wallet', 'CASH') RETURNING id"
    )
    food = scalar(
        "INSERT INTO app.categories (user_id, name, kind) VALUES (:u, 'Food', 'EXPENSE') "
        "RETURNING id"
    )
    snapshot = snapshot_values(user_id, bank)
    run(INSERT_SNAPSHOT, snapshot)
    expense = scalar(
        "INSERT INTO app.transactions (user_id, account_id, category_id, txn_type, direction, "
        "amount_inr, txn_date, merchant_or_title) VALUES (:u, :a, :c, 'EXPENSE', 'DEBIT', "
        "'250.00', '2026-01-01', 'Swiggy') RETURNING id",
        a=bank,
        c=food,
    )
    run(
        text(
            "INSERT INTO app.snapshot_transaction_decisions (user_id, account_id, snapshot_id, "
            "transaction_id, decision) VALUES (:u, :a, :s, :t, 'INCLUDED_IN_SNAPSHOT')"
        ),
        {"u": user_id, "a": bank, "s": snapshot["id"], "t": expense},
    )
    transfer = str(uuid.uuid4())
    run(
        text(
            "INSERT INTO app.transfers (id, user_id, from_account_id, to_account_id, amount_inr, "
            "transfer_date) VALUES (:id, :u, :f, :t, '500.00', '2026-01-02')"
        ),
        {"id": transfer, "u": user_id, "f": bank, "t": wallet},
    )
    for account, txn_type, direction in (
        (bank, "TRANSFER_OUT", "DEBIT"),
        (wallet, "TRANSFER_IN", "CREDIT"),
    ):
        run(
            text(
                "INSERT INTO app.transactions (user_id, account_id, transfer_id, txn_type, "
                "direction, amount_inr, txn_date, merchant_or_title) VALUES (:u, :a, :tr, "
                ":ty, :d, '500.00', '2026-01-02', 'Transfer')"
            ),
            {"u": user_id, "a": account, "tr": transfer, "ty": txn_type, "d": direction},
        )
    run(
        text(
            "INSERT INTO app.budgets (user_id, category_id, month_start, limit_inr) "
            "VALUES (:u, :c, '2026-01-01', '1000.00')"
        ),
        {"u": user_id, "c": food},
    )
    rule = scalar(
        "INSERT INTO app.recurring_rules (user_id, account_id, title, rule_type, amount_inr, "
        "cadence, anchor_date) VALUES (:u, :a, 'Rent', 'EXPENSE', '25000.00', 'MONTHLY', "
        "'2026-01-31') RETURNING id",
        a=bank,
    )
    run(
        text(
            "INSERT INTO app.scheduled_occurrences (user_id, rule_id, account_id, title, "
            "occurrence_type, expected_date, expected_amount_inr, status) VALUES (:u, :r, :a, "
            "'Rent', 'EXPENSE', '2026-03-01', '25000.00', 'PENDING')"
        ),
        {"u": user_id, "r": rule, "a": bank},
    )
    goal = scalar(
        "INSERT INTO app.savings_goals (user_id, name, target_amount_inr) "
        "VALUES (:u, 'Trip', '50000.00') RETURNING id"
    )
    run(
        text(
            "INSERT INTO app.planned_savings_allocations (user_id, goal_id, allocation_date, "
            "amount_inr) VALUES (:u, :g, '2026-04-01', '1000.00')"
        ),
        {"u": user_id, "g": goal},
    )
    batch = scalar(
        "INSERT INTO app.csv_import_batches (user_id, account_id, filename, file_sha256) "
        "VALUES (:u, :a, 'march.csv', :h) RETURNING id",
        a=bank,
        h="c" * 64,
    )
    run(
        text(
            "INSERT INTO app.csv_import_rows (user_id, batch_id, row_number, row_fingerprint, "
            "status, parsed_txn_date, parsed_txn_type, parsed_amount_inr, "
            "parsed_merchant_or_title) VALUES (:u, :b, 1, :f, 'VALID', '2026-03-01', 'EXPENSE', "
            "'250.00', 'Swiggy')"
        ),
        {"u": user_id, "b": batch, "f": "f" * 64},
    )
    run(
        text(
            "INSERT INTO app.purchase_scenarios (user_id, title, purchase_amount_inr, "
            "target_date) VALUES (:u, 'Phone', '25000.00', '2026-04-01')"
        ),
        {"u": user_id},
    )
    run(
        text(
            "INSERT INTO app.idempotency_keys (user_id, method, route_template, "
            "idempotency_key, request_hash, claim_token, status, locked_until, expires_at) "
            "VALUES (:u, 'POST', '/api/v1/transactions', 'seed-key', :h, gen_random_uuid(), "
            "'IN_PROGRESS', now() + interval '60 seconds', now() + interval '24 hours')"
        ),
        {"u": user_id, "h": "a" * 64},
    )
    run(
        text(
            "INSERT INTO app.audit_events (user_id, event_type, entity_type, entity_id, "
            "request_id, metadata) VALUES (:u, 'transaction.created', 'transaction', :t, "
            "'req-seed-1', CAST('{\"amount_inr\": \"250.00\"}' AS jsonb))"
        ),
        {"u": user_id, "t": expense},
    )
    admin_conn.commit()  # the deferred transfer validator (FDE02) runs here


def table_counts(admin_conn: Connection, user_id: str) -> dict[str, int]:
    counts = {
        table: int(
            admin_conn.execute(
                text(f"SELECT count(*) FROM app.{table} WHERE user_id = :u"),  # noqa: S608
                {"u": user_id},
            ).scalar_one()
        )
        for table in USER_TABLES
    }
    admin_conn.rollback()
    return counts


def table_digests(admin_conn: Connection, user_id: str) -> dict[str, str]:
    digests = {
        table: str(
            admin_conn.execute(
                text(
                    f"SELECT md5(coalesce(string_agg(t::text, '|' ORDER BY t::text), '')) "  # noqa: S608
                    f"FROM app.{table} AS t WHERE t.user_id = :u"
                ),
                {"u": user_id},
            ).scalar_one()
        )
        for table in USER_TABLES
    }
    admin_conn.rollback()
    return digests


# --- API ---------------------------------------------------------------------------------------


def test_status_is_null_before_any_request(alice: User) -> None:
    assert alice.ok("GET", "/me/deletion") == {"deletion_request": None}


@pytest.mark.parametrize(
    "body",
    [None, {}, {"confirm_phrase": "delete"}, {"confirm_phrase": " DELETE"}, {**CONFIRM, "x": 1}],
)
def test_request_requires_the_exact_confirmation_phrase(alice: User, body: Any) -> None:
    assert_error(alice.request("POST", "/me/deletion", body), 422, "VALIDATION_ERROR")
    assert alice.deletion() is None


def test_request_creates_pending_and_locks_the_account(
    alice: User, bob: User, admin_conn: Connection
) -> None:
    alice.ok("GET", "/me")  # provisions the profile
    created = alice.request_deletion()
    assert created["status"] == "PENDING_AUTH_DELETION"
    assert set(created) == {
        "id",
        "status",
        "requested_at",
        "auth_deleted_at",
        "completed_at",
        "failed_at",
        "failure_stage",
        "attempt_count",
    }
    assert created["requested_at"].endswith("Z")
    assert alice.deletion() == created

    # The M2 profile flag is kept in step.
    flagged = admin_conn.execute(
        text("SELECT deletion_requested_at IS NOT NULL FROM app.user_profiles WHERE user_id = :u"),
        {"u": alice.id},
    ).scalar_one()
    admin_conn.rollback()
    assert flagged is True

    assert_error(alice.request("POST", "/me/deletion", CONFIRM), 409, "DELETION_ALREADY_REQUESTED")
    for method, path, body in (
        ("GET", "/me", None),
        ("PATCH", "/me", {"display_name": "x"}),
        ("GET", "/accounts", None),
        ("POST", "/accounts", {"name": "Bank", "account_type": "BANK_SAVINGS"}),
        ("GET", "/audit-events", None),
        ("GET", "/sts", None),
    ):
        assert_error(alice.request(method, path, body), 403, "ACCOUNT_DELETION_IN_PROGRESS")
    # Idempotent writes are locked before any key is claimed.
    response = alice.request(
        "POST",
        "/accounts",
        {"name": "Bank", "account_type": "BANK_SAVINGS"},
        headers={"Idempotency-Key": "locked-1"},
    )
    assert_error(response, 403, "ACCOUNT_DELETION_IN_PROGRESS")
    assert table_counts(admin_conn, alice.id)["idempotency_keys"] == 0

    # Bob is unaffected.
    bob.ok("GET", "/me")
    bob.ok("POST", "/accounts", {"name": "Bank", "account_type": "BANK_SAVINGS"}, 201)
    assert bob.deletion() is None


def test_request_without_a_profile_still_locks(alice: User, admin_conn: Connection) -> None:
    alice.request_deletion()
    assert_error(alice.request("GET", "/me"), 403, "ACCOUNT_DELETION_IN_PROGRESS")
    assert table_counts(admin_conn, alice.id)["user_profiles"] == 0  # never provisioned


# --- worker: full three-step pipeline ---------------------------------------------------------


def test_full_pipeline_purges_every_row_of_alice_and_nothing_of_bob(
    alice: User,
    bob: User,
    admin_conn: Connection,
    worker: AccountDeletionWorker,
    auth: FakeAuthAdmin,
) -> None:
    seed_everything(admin_conn, alice.id)
    seed_everything(admin_conn, bob.id)
    alice_before = table_counts(admin_conn, alice.id)
    assert all(count >= 1 for count in alice_before.values()), alice_before
    assert alice_before["transactions"] == 3  # expense + both transfer legs
    bob_counts, bob_digests = table_counts(admin_conn, bob.id), table_digests(admin_conn, bob.id)

    request = alice.request_deletion()
    results = worker.run_until_idle()

    assert [(r.step, r.outcome) for r in results] == [
        ("AUTH_DELETE", "AUTH_DELETED"),
        ("DB_PURGE", "COMPLETED"),
    ]
    assert {str(r.request_id) for r in results} == {request["id"]}
    assert auth.calls == [UUID(alice.id)]

    assert table_counts(admin_conn, alice.id) == dict.fromkeys(USER_TABLES, 0)
    assert table_counts(admin_conn, bob.id) == bob_counts
    assert table_digests(admin_conn, bob.id) == bob_digests

    row = request_row(admin_conn, alice.id)
    assert row.status == "COMPLETED"
    assert row.auth_deleted_at is not None
    assert row.completed_at is not None
    assert row.lease_token is None
    assert row.lease_expires_at is None
    assert row.last_error is None
    assert row.attempt_count == 2  # one claim per step

    # The record survives and keeps the (still valid) token locked out; nothing is
    # re-provisioned for the purged user.
    assert alice.deletion()["status"] == "COMPLETED"
    assert_error(alice.request("GET", "/me"), 403, "ACCOUNT_DELETION_IN_PROGRESS")
    assert_error(
        alice.request("POST", "/me/deletion", CONFIRM), 403, "ACCOUNT_DELETION_IN_PROGRESS"
    )
    assert table_counts(admin_conn, alice.id)["user_profiles"] == 0
    bob.ok("GET", "/me")
    assert worker.run_until_idle() == []


@pytest.mark.parametrize("status", [200, 204, 404])
def test_auth_success_or_already_gone_moves_to_auth_deleted(
    alice: User,
    admin_conn: Connection,
    worker: AccountDeletionWorker,
    auth: FakeAuthAdmin,
    status: int,
) -> None:
    auth.status = status
    alice.request_deletion()
    job = worker.claim()
    assert job is not None
    assert job.status == "PENDING_AUTH_DELETION"
    assert job.attempt_count == 1
    result = worker._delete_auth_user(job)  # Step 2 only
    assert result.outcome == "AUTH_DELETED"
    row = request_row(admin_conn, alice.id)
    assert row.status == "AUTH_DELETED"
    assert row.auth_deleted_at is not None
    assert row.lease_token is None
    assert row.last_error is None
    assert row.next_attempt_at <= row.updated_at  # due again at once for Step 3
    assert alice.deletion()["status"] == "AUTH_DELETED"


@pytest.mark.parametrize(
    ("status", "raises"),
    [(500, False), (401, False), (403, False), (429, False), (None, False), (None, True)],
)
def test_auth_failure_moves_to_failed(  # noqa: PLR0917
    alice: User,
    admin_conn: Connection,
    worker: AccountDeletionWorker,
    auth: FakeAuthAdmin,
    status: int | None,
    raises: bool,
) -> None:
    auth.status, auth.raises = status, raises
    alice.request_deletion()
    results = worker.run_until_idle()
    assert [(r.step, r.outcome) for r in results] == [("AUTH_DELETE", "FAILED")]
    row = request_row(admin_conn, alice.id)
    assert (row.status, row.failure_stage) == ("FAILED", "AUTH_DELETE")
    assert row.failed_at is not None
    assert row.lease_token is None
    assert row.last_error.startswith(f"auth delete returned HTTP {status or 'none'}")
    # FAILED is not claimable: only an operator requeue brings it back.
    assert worker.run_until_idle() == []
    view = alice.deletion()
    assert (view["status"], view["failure_stage"]) == ("FAILED", "AUTH_DELETE")
    assert "last_error" not in view
    assert_error(alice.request("GET", "/me"), 403, "ACCOUNT_DELETION_IN_PROGRESS")
    assert_error(alice.request("POST", "/me/deletion", CONFIRM), 409, "DELETION_ALREADY_REQUESTED")


def test_last_error_is_sanitized(
    alice: User, admin_conn: Connection, worker: AccountDeletionWorker, auth: FakeAuthAdmin
) -> None:
    jwt_like = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJl"
    auth.status, auth.summary = 401, f"Bearer {jwt_like} apikey=sb_secret_123 \x00 done"
    alice.request_deletion()
    worker.run_until_idle()
    error = request_row(admin_conn, alice.id).last_error
    assert jwt_like not in error
    assert "eyJ" not in error
    assert "sb_secret_123" not in error
    assert "\x00" not in error
    assert len(error) <= 200


# --- operator requeue ---------------------------------------------------------------------------


def requeue(operator_conn: Connection, request_id: str, reason: str) -> str:
    try:
        status = operator_conn.execute(
            text("SELECT app.requeue_failed_deletion(:id, :reason)"),
            {"id": request_id, "reason": reason},
        ).scalar_one()
        operator_conn.commit()
    except DBAPIError:
        operator_conn.rollback()
        raise
    return str(status)


def expect_routine_error(call: Any, message: str) -> None:
    with pytest.raises(DBAPIError) as exc:
        call()
    assert sqlstate(exc) == ROUTINE_ERROR
    assert message in str(exc.value)


def test_requeue_validation_and_retry_to_completion(
    alice: User,
    admin_conn: Connection,
    operator_conn: Connection,
    worker: AccountDeletionWorker,
    auth: FakeAuthAdmin,
) -> None:
    seed_everything(admin_conn, alice.id)
    auth.status = 503
    request_id = alice.request_deletion()["id"]
    worker.run_until_idle()
    assert request_row(admin_conn, alice.id).status == "FAILED"

    expect_routine_error(
        lambda: requeue(operator_conn, request_id, " too short "), "DELETION_REASON_INVALID"
    )
    expect_routine_error(
        lambda: requeue(operator_conn, request_id, "x" * 501), "DELETION_REASON_INVALID"
    )
    expect_routine_error(
        lambda: requeue(operator_conn, request_id, "Supabase outage resolved"),
        "DELETION_REQUEUE_TOO_SOON",
    )
    expect_routine_error(
        lambda: requeue(operator_conn, str(uuid.uuid4()), "Supabase outage resolved"),
        "DELETION_REQUEST_NOT_FOUND",
    )
    backdate_failure(admin_conn, request_id)
    assert (
        requeue(operator_conn, request_id, "  Supabase outage resolved  ")
        == "PENDING_AUTH_DELETION"
    )

    row = request_row(admin_conn, alice.id)
    assert row.status == "PENDING_AUTH_DELETION"
    assert (row.requeue_count, row.operator_reason) == (1, "Supabase outage resolved")
    assert row.requeued_at is not None
    assert (row.failed_at, row.failure_stage, row.last_error) == (None, None, None)
    expect_routine_error(
        lambda: requeue(operator_conn, request_id, "Supabase outage resolved"),
        "DELETION_WRONG_STATUS",
    )

    auth.status = 204
    results = worker.run_until_idle()
    assert [r.outcome for r in results] == ["AUTH_DELETED", "COMPLETED"]
    assert table_counts(admin_conn, alice.id) == dict.fromkeys(USER_TABLES, 0)
    assert request_row(admin_conn, alice.id).requeue_count == 1


def test_requeue_at_most_three_times(
    alice: User,
    admin_conn: Connection,
    operator_conn: Connection,
    worker: AccountDeletionWorker,
    auth: FakeAuthAdmin,
) -> None:
    auth.status = 500
    request_id = alice.request_deletion()["id"]
    for attempt in range(1, 4):
        worker.run_until_idle()
        backdate_failure(admin_conn, request_id)
        requeue(operator_conn, request_id, f"operator retry number {attempt}")
    worker.run_until_idle()
    backdate_failure(admin_conn, request_id)
    row = request_row(admin_conn, alice.id)
    assert (row.status, row.requeue_count) == ("FAILED", 3)
    expect_routine_error(
        lambda: requeue(operator_conn, request_id, "one more operator retry"),
        "DELETION_REQUEUE_LIMIT",
    )
    assert len(auth.calls) == 4


# --- Step 3 retry on purge failure --------------------------------------------------------------


@pytest.fixture
def failing_budget_delete(admin_conn: Connection) -> Iterator[None]:
    """A test-only trigger that makes deleting a budget fail mid-purge."""
    admin_conn.execute(
        text(
            "CREATE FUNCTION app.test_m11_fail_budget_delete() RETURNS trigger "
            "LANGUAGE plpgsql SET search_path = '' AS $$ BEGIN "
            "RAISE EXCEPTION 'simulated purge failure'; END $$"
        )
    )
    admin_conn.execute(
        text(
            "CREATE TRIGGER test_m11_fail_budget_delete BEFORE DELETE ON app.budgets "
            "FOR EACH ROW EXECUTE FUNCTION app.test_m11_fail_budget_delete()"
        )
    )
    admin_conn.commit()
    try:
        yield
    finally:
        admin_conn.rollback()
        admin_conn.execute(
            text("DROP TRIGGER IF EXISTS test_m11_fail_budget_delete ON app.budgets")
        )
        admin_conn.execute(text("DROP FUNCTION IF EXISTS app.test_m11_fail_budget_delete()"))
        admin_conn.commit()


def test_purge_failure_keeps_auth_deleted_and_retries_step_three(  # noqa: PLR0917
    alice: User,
    bob: User,
    admin_conn: Connection,
    worker: AccountDeletionWorker,
    auth: FakeAuthAdmin,
    failing_budget_delete: None,
) -> None:
    seed_everything(admin_conn, alice.id)
    seed_everything(admin_conn, bob.id)
    alice_before = table_counts(admin_conn, alice.id)
    alice.request_deletion()

    results = worker.run_until_idle()
    assert [(r.step, r.outcome) for r in results] == [
        ("AUTH_DELETE", "AUTH_DELETED"),
        ("DB_PURGE", "PURGE_RETRY_SCHEDULED"),
    ]
    row = request_row(admin_conn, alice.id)
    assert row.status == "AUTH_DELETED"  # never FAILED
    assert row.failure_stage is None
    assert row.failed_at is None
    assert row.last_error == "database purge failed (SQLSTATE P0001)"
    assert row.lease_token is None
    assert row.next_attempt_at > row.updated_at  # backoff
    assert table_counts(admin_conn, alice.id) == alice_before  # rolled back atomically
    assert worker.run_until_idle() == []  # not due yet
    assert auth.calls == [UUID(alice.id)]

    # Fix the cause; the next due run goes straight to Step 3 (no second Auth call).
    admin_conn.execute(text("DROP TRIGGER test_m11_fail_budget_delete ON app.budgets"))
    admin_conn.commit()
    make_due(admin_conn, alice.id)
    results = worker.run_until_idle()
    assert [(r.step, r.outcome) for r in results] == [("DB_PURGE", "COMPLETED")]
    assert auth.calls == [UUID(alice.id)]
    assert table_counts(admin_conn, alice.id) == dict.fromkeys(USER_TABLES, 0)
    assert all(count >= 1 for count in table_counts(admin_conn, bob.id).values())
    assert request_row(admin_conn, alice.id).last_error is None


# --- leases and step guards ---------------------------------------------------------------------


def test_claim_respects_leases_backoff_and_skip_locked(
    alice: User,
    bob: User,
    admin_conn: Connection,
    db_env: dict[str, str],
    worker: AccountDeletionWorker,
) -> None:
    alice.request_deletion()
    bob.request_deletion()

    # Two workers in open transactions never claim the same row (FOR UPDATE SKIP LOCKED).
    for first in connect(db_env["WORKER_DATABASE_URL"]):
        for second in connect(db_env["WORKER_DATABASE_URL"]):
            one = first.execute(text("SELECT * FROM app.claim_deletion_job(60)")).one()
            two = second.execute(text("SELECT * FROM app.claim_deletion_job(60)")).one()
            assert {str(one.job_user_id), str(two.job_user_id)} == {alice.id, bob.id}
            first.commit()
            second.commit()

    # Both are leased now: nothing else is due.
    assert worker.claim() is None
    # An expired lease is claimable again (attempt_count keeps counting).
    admin_conn.execute(
        text(
            "UPDATE app.account_deletion_requests "
            "SET lease_expires_at = now() - interval '1 second' WHERE user_id = :u"
        ),
        {"u": alice.id},
    )
    admin_conn.commit()
    job = worker.claim()
    assert job is not None
    assert str(job.user_id) == alice.id
    assert job.attempt_count == 2

    # A future next_attempt_at is not due.
    admin_conn.execute(
        text(
            "UPDATE app.account_deletion_requests SET lease_token = NULL, lease_expires_at = NULL, "
            "next_attempt_at = now() + interval '1 hour'"
        )
    )
    admin_conn.commit()
    assert worker.claim() is None


def test_routines_check_lease_and_status(
    alice: User, worker: AccountDeletionWorker, worker_conn: Connection
) -> None:
    request_id = alice.request_deletion()["id"]
    job = worker.claim()
    assert job is not None

    def call(sql: str, **params: Any) -> Any:
        try:
            return worker_conn.execute(text(sql), params).scalar_one()
        finally:
            worker_conn.rollback()

    record = "SELECT app.record_auth_deletion_result(:id, :lease, 204)"
    purge = "SELECT app.execute_user_purge(:id, :lease)"
    expect_routine_error(
        lambda: call(record, id=request_id, lease=str(uuid.uuid4())), "DELETION_LEASE_NOT_HELD"
    )
    expect_routine_error(lambda: call(record, id=request_id, lease=None), "DELETION_LEASE_NOT_HELD")
    expect_routine_error(
        lambda: call(purge, id=request_id, lease=str(job.lease_token)), "DELETION_WRONG_STATUS"
    )
    expect_routine_error(
        lambda: call(record, id=str(uuid.uuid4()), lease=str(job.lease_token)),
        "DELETION_REQUEST_NOT_FOUND",
    )
    expect_routine_error(
        lambda: call("SELECT count(*) FROM app.claim_deletion_job(0)"), "DELETION_INVALID_LEASE"
    )

    assert worker._delete_auth_user(job).outcome == "AUTH_DELETED"
    # The Step 2 lease is spent: recording again is refused.
    expect_routine_error(
        lambda: call(record, id=request_id, lease=str(job.lease_token)), "DELETION_WRONG_STATUS"
    )
    expect_routine_error(
        lambda: call(purge, id=request_id, lease=str(job.lease_token)), "DELETION_LEASE_NOT_HELD"
    )
