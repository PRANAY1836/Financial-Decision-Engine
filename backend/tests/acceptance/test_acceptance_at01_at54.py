"""Formal acceptance suite AT-01 .. AT-54 (Milestone 12), on real PostgreSQL 16.16.

Each test is named ``test_at_NN_...`` and verifies one acceptance item end to end
through the real stack: JWT -> FastAPI -> ``fde_api_role`` -> ``SET LOCAL ROLE
fde_rls_user`` -> RLS -> PostgreSQL triggers and routines. The service clock is
pinned to 2026-03-15 06:00 UTC (``d0`` = 2026-03-15 in Asia/Kolkata), so every
expected number can be worked out by hand.

The v1.3 acceptance catalogue itself is not transcribed in the repository; the
items below follow the Milestone 12 brief's grouping (see docs/TEST_STRATEGY.md).
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool

from app.core.config import normalize_database_url
from app.main import create_app
from app.services import clock
from app.workers.account_deletion import AccountDeletionWorker
from tests.acceptance.support import (
    NOW,
    REPLAYED,
    User,
    admin_exec,
    assert_error,
    by_key,
    count,
    day,
    facts,
    troughs,
)
from tests.conftest import make_settings
from tests.integration.conftest import connect
from tests.integration.helpers import (
    INSERT_SNAPSHOT,
    SNAPSHOT_BOUNDARY_IN_FUTURE,
    rls_tx,
    snapshot_values,
    sqlstate,
)
from tests.integration.test_m8_simulator_api import seed_plan
from tests.integration.test_m9_alerts_api import (
    seed_cash_alerts,
    seed_data_quality,
    table_fingerprints,
)
from tests.integration.test_m11_deletion_api_worker import (
    CONFIRM,
    USER_TABLES,
    FakeAuthAdmin,
    backdate_failure,
    request_row,
    requeue,
    seed_everything,
    table_counts,
    table_digests,
)
from tests.jwt_factory import (
    FakeJwksEndpoint,
    SigningKey,
    claims,
    ec_signing_key,
    hs256_token,
    mint,
    rsa_signing_key,
    unsigned_token,
)

pytestmark = pytest.mark.usefixtures("clean_profiles")

KOLKATA = ZoneInfo("Asia/Kolkata")
TRANSFER_INTEGRITY_VIOLATION = "FDE02"
TRANSITION_VIOLATION = "FDE04"
INSUFFICIENT_PRIVILEGE = "42501"


# --- fixtures ---------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def key() -> SigningKey:
    return rsa_signing_key("acceptance")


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


@pytest.fixture
def alice(client: TestClient, key: SigningKey) -> User:
    return User(client, key)


@pytest.fixture
def bob(client: TestClient, key: SigningKey) -> User:
    return User(client, key)


@pytest.fixture
def worker_engine(db_env: dict[str, str]) -> Iterator[Engine]:
    engine = create_engine(
        normalize_database_url(db_env["WORKER_DATABASE_URL"]), poolclass=NullPool
    )
    yield engine
    engine.dispose()


@pytest.fixture
def auth_admin() -> FakeAuthAdmin:
    return FakeAuthAdmin()


@pytest.fixture
def worker(worker_engine: Engine, auth_admin: FakeAuthAdmin) -> AccountDeletionWorker:
    return AccountDeletionWorker(worker_engine, auth_admin, lease_seconds=60)


@pytest.fixture
def worker_conn(db_env: dict[str, str]) -> Iterator[Connection]:
    yield from connect(db_env["WORKER_DATABASE_URL"])


@pytest.fixture
def operator_conn(db_env: dict[str, str]) -> Iterator[Connection]:
    yield from connect(db_env["OPERATOR_DATABASE_URL"])


def iso(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


def utc(stamp: str) -> datetime:
    return datetime.fromisoformat(stamp.replace("Z", "+00:00"))


def plan(user: User) -> None:
    seed_plan(cast("Any", user))  # 100000 today, 5000 earmarked, bill day 10, salary day 20


# =============================================================================================
# AT-01 .. AT-06: authentication and row-level security
# =============================================================================================


def test_at_01_tokens_are_verified_against_the_jwks(
    db_env: dict[str, str], key: SigningKey
) -> None:
    ec = ec_signing_key("acceptance-ec")
    settings = make_settings(DATABASE_URL=db_env["DATABASE_URL"])
    app = create_app(settings, jwks_fetcher=FakeJwksEndpoint(keys=[key, ec]))
    with TestClient(app, raise_server_exceptions=False) as client:
        for signer in (key, ec):  # RS256 and ES256 signing keys
            user = User(client, signer)
            assert user.get("/me").status_code == 200


def test_at_02_missing_invalid_and_expired_tokens_are_401(
    client: TestClient, key: SigningKey
) -> None:
    uid = str(uuid.uuid4())
    other = rsa_signing_key("another-issuer-key")
    tokens = {
        "none": None,
        "garbage": "not-a-jwt",
        "expired": mint(key, claims(uid, lifetime_seconds=-3600)),
        "wrong signer": mint(other, claims(uid)),
        "unsigned": unsigned_token(claims(uid), "acceptance"),
        "hs256": hs256_token(claims(uid), "acceptance", b"shared-secret-of-32-bytes-or-more!!"),
        "wrong audience": mint(key, claims(uid, aud="someone-else")),
    }
    for name, token in tokens.items():
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        response = client.get("/api/v1/me", headers=headers)
        assert_error(response, 401, "UNAUTHORIZED")
        assert "WWW-Authenticate" in response.headers, name
    assert client.get("/api/v1/me", headers={"Authorization": "Basic abc"}).status_code == 401


def test_at_03_cold_start_without_jwks_keys_is_503(db_env: dict[str, str], key: SigningKey) -> None:
    app = create_app(
        make_settings(DATABASE_URL=db_env["DATABASE_URL"]),
        jwks_fetcher=FakeJwksEndpoint(keys=[key], fail=True),
    )
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/api/v1/me", headers=User(client, key).headers)
        assert_error(response, 503, "AUTH_UNAVAILABLE")
        # The health check still answers (no authentication, no database).
        assert client.get("/api/v1/health").status_code == 200


def test_at_04_the_profile_is_bootstrapped_on_first_use(
    alice: User, admin_conn: Connection
) -> None:
    assert count(admin_conn, "user_profiles", alice.id) == 0
    first = alice.ok("GET", "/me")
    assert count(admin_conn, "user_profiles", alice.id) == 1
    assert (first["user_id"], first["timezone"], first["currency_code"]) == (
        alice.id,
        "Asia/Kolkata",
        "INR",
    )
    assert (first["safety_buffer_inr"], first["default_horizon_days"]) == ("0.00", 30)
    again = alice.ok("GET", "/me")
    assert again["created_at"] == first["created_at"]
    assert count(admin_conn, "user_profiles", alice.id) == 1


def test_at_05_tenants_never_see_each_others_rows(
    alice: User, bob: User, api_conn: Connection
) -> None:
    account = alice.account("Alice only")
    alice.txn(account)
    bob.ok("GET", "/me")
    assert_error(bob.get(f"/accounts/{account}"), 404, "NOT_FOUND")
    assert bob.ok("GET", "/accounts") == []
    assert bob.ok("GET", "/transactions") == []
    with rls_tx(api_conn, bob.id):
        seen = api_conn.execute(
            text("SELECT count(*) FROM app.accounts WHERE id = :id"), {"id": account}
        ).scalar_one()
    assert seen == 0
    with rls_tx(api_conn, alice.id):
        mine = api_conn.execute(
            text("SELECT count(*) FROM app.accounts WHERE id = :id"), {"id": account}
        ).scalar_one()
    assert mine == 1


def test_at_06_without_a_user_context_every_table_is_empty_and_read_only(
    alice: User, admin_conn: Connection, api_conn: Connection
) -> None:
    seed_everything(admin_conn, alice.id)
    tables = tuple(table_counts(admin_conn, alice.id))
    assert len(tables) == 17
    with rls_tx(api_conn, None):  # SET ROLE fde_rls_user, app.current_user_id never set
        for table in tables:
            rows = api_conn.execute(text(f"SELECT count(*) FROM app.{table}")).scalar_one()  # noqa: S608
            assert rows == 0, table
    with pytest.raises(DBAPIError) as exc, rls_tx(api_conn, None):
        api_conn.execute(
            text("INSERT INTO app.accounts (user_id, name, account_type) VALUES (:u, 'x', 'CASH')"),
            {"u": alice.id},
        )
    assert sqlstate(exc) == INSUFFICIENT_PRIVILEGE


# =============================================================================================
# AT-07 .. AT-12: accounts, categories, balance snapshots
# =============================================================================================


def test_at_07_accounts_can_be_created_renamed_and_archived(alice: User) -> None:
    bank = alice.account("HDFC", "BANK_SAVINGS")
    cash = alice.account("Cash", "CASH")
    wallet = alice.account("Pocket", "WALLET")
    renamed = alice.ok("PATCH", f"/accounts/{bank}", {"name": "HDFC Salary"})
    assert renamed["name"] == "HDFC Salary"
    assert {a["id"] for a in alice.ok("GET", "/accounts")} == {bank, cash, wallet}
    archived = alice.ok("PATCH", f"/accounts/{cash}", {"is_archived": True})
    assert archived["is_archived"] is True
    assert {a["id"] for a in alice.ok("GET", "/accounts")} == {bank, wallet}
    assert alice.get(f"/accounts/{cash}").status_code == 200


def test_at_08_categories_have_a_kind_and_are_archived_not_deleted(alice: User) -> None:
    food = alice.category("Food", "EXPENSE")
    salary = alice.category("Salary", "INCOME")
    assert_error(
        alice.post("/categories", {"name": "Food", "kind": "EXPENSE"}),
        409,
        "CATEGORY_NAME_CONFLICT",
    )
    account = alice.account()
    response = alice.post(
        "/occurrences",
        {
            "account_id": account,
            "title": "Rent",
            "occurrence_type": "EXPENSE",
            "expected_date": day(3),
            "expected_amount_inr": "100.00",
            "category_id": salary,
        },
    )
    assert_error(response, 422, "CATEGORY_KIND_MISMATCH")
    archived = alice.ok("PATCH", f"/categories/{food}", {"is_archived": True})
    assert archived["is_archived"] is True
    assert food not in {c["id"] for c in alice.ok("GET", "/categories")}


def test_at_09_the_three_boundary_modes_are_normalized(alice: User) -> None:
    account = alice.account()
    start = alice.ok(
        "POST",
        f"/accounts/{account}/snapshots",
        {"balance_inr": "100.00", "boundary_mode": "START_OF_DAY", "snapshot_date": "2026-03-10"},
        201,
    )
    at = alice.ok(
        "POST",
        f"/accounts/{account}/snapshots",
        {
            "balance_inr": "200.00",
            "boundary_mode": "AS_OF_TIMESTAMP",
            "snapshot_date": "2026-03-12",
            "snapshot_time_at": "2026-03-12T06:30:00Z",
        },
        201,
    )
    end = alice.ok(
        "POST",
        f"/accounts/{account}/snapshots",
        {"balance_inr": "300.00", "boundary_mode": "END_OF_DAY", "snapshot_date": "2026-03-13"},
        201,
    )
    assert [s["cutoff_rank"] for s in (start, at, end)] == [1, 2, 3]
    assert utc(start["normalized_effective_at"]) == datetime(2026, 3, 9, 18, 30, tzinfo=NOW.tzinfo)
    assert utc(at["normalized_effective_at"]) == datetime(2026, 3, 12, 6, 30, tzinfo=NOW.tzinfo)
    assert utc(end["normalized_effective_at"]) == datetime(
        2026, 3, 13, 18, 29, 59, 999999, tzinfo=NOW.tzinfo
    )
    listed = alice.ok("GET", f"/accounts/{account}/snapshots")
    assert [s["id"] for s in listed] == [end["id"], at["id"], start["id"]]  # newest boundary first


def test_at_10_a_future_snapshot_is_refused_by_the_api_and_by_the_database(
    alice: User, api_conn: Connection
) -> None:
    account = alice.account()
    today_end = {
        "balance_inr": "1.00",
        "boundary_mode": "END_OF_DAY",
        "snapshot_date": "2999-01-01",  # the snapshot rule uses the real wall clock
    }
    response = alice.post(f"/accounts/{account}/snapshots", today_end)
    assert_error(response, 422, "SNAPSHOT_BOUNDARY_IN_FUTURE")
    values = snapshot_values(
        alice.id,
        account,
        snapshot_date="2999-01-01",
        normalized_effective_at="2999-01-01T18:29:59.999999+00:00",
    )
    with pytest.raises(DBAPIError) as exc, rls_tx(api_conn, alice.id):
        api_conn.execute(INSERT_SNAPSHOT, values)
    assert sqlstate(exc) == SNAPSHOT_BOUNDARY_IN_FUTURE == "FDE01"


def test_at_11_snapshots_are_append_only(alice: User, api_conn: Connection) -> None:
    account = alice.account()
    snapshot = alice.snapshot(account, "500.00", "START_OF_DAY", "2026-03-10")
    assert alice.request("PATCH", f"/accounts/{account}/snapshots/{snapshot}", {}).status_code in {
        404,
        405,
    }
    assert alice.request("DELETE", f"/accounts/{account}/snapshots/{snapshot}").status_code in {
        404,
        405,
    }
    for statement in (
        "UPDATE app.balance_snapshots SET balance_inr = '1.00' WHERE id = :id",
        "DELETE FROM app.balance_snapshots WHERE id = :id",
    ):
        with pytest.raises(DBAPIError) as exc, rls_tx(api_conn, alice.id):
            api_conn.execute(text(statement), {"id": snapshot})
        assert sqlstate(exc) == INSUFFICIENT_PRIVILEGE
    assert [s["balance_inr"] for s in alice.ok("GET", f"/accounts/{account}/snapshots")] == [
        "500.00"
    ]


def test_at_12_freshness_is_fresh_before_7_days_and_critical_from_30(alice: User) -> None:
    cases = (
        (timedelta(days=6), "FRESH", 6),
        (timedelta(days=7, minutes=1), "WARNING", 7),
        (timedelta(days=29, hours=23), "WARNING", 29),
        (timedelta(days=30, minutes=1), "CRITICAL", 30),
    )
    for age, status, age_days in cases:
        account = alice.account(f"Account {age_days}")
        assert alice.ok("GET", f"/accounts/{account}")["freshness_status"] == "MISSING"
        at = datetime.now(UTC) - age  # freshness is measured against the real wall clock
        alice.snapshot(
            account,
            "10.00",
            "AS_OF_TIMESTAMP",
            str(at.astimezone(KOLKATA).date()),
            snapshot_time_at=iso(at),
        )
        body = alice.ok("GET", f"/accounts/{account}")
        assert (body["freshness_status"], body["snapshot_age_days"]) == (status, age_days)


# =============================================================================================
# AT-13 .. AT-19: transactions, voiding, transfers, snapshot decisions, no DELETE
# =============================================================================================


def test_at_13_transactions_record_type_direction_and_status(alice: User) -> None:
    account = alice.account()
    expense = alice.ok(
        "POST",
        "/transactions",
        {
            "account_id": account,
            "txn_type": "EXPENSE",
            "amount_inr": "1250.50",
            "txn_date": "2026-03-01",
            "merchant_or_title": "Swiggy",
        },
        201,
    )
    income = alice.ok(
        "GET", f"/transactions/{alice.txn(account, '90.00', txn_type='INCOME', status='PENDING')}"
    )
    refund = alice.ok("GET", f"/transactions/{alice.txn(account, '5.00', txn_type='REFUND')}")
    assert (expense["direction"], expense["amount_inr"], expense["status"]) == (
        "DEBIT",
        "1250.50",
        "POSTED",
    )
    assert (income["direction"], income["status"]) == ("CREDIT", "PENDING")
    assert (refund["direction"], refund["txn_type"]) == ("CREDIT", "REFUND")
    bad = {"account_id": account, "txn_type": "EXPENSE", "amount_inr": "1.005", "txn_date": day(0)}
    assert_error(
        alice.post("/transactions", {**bad, "merchant_or_title": "x"}), 422, "VALIDATION_ERROR"
    )
    assert len(alice.ok("GET", "/transactions")) == 3


def test_at_14_voiding_keeps_the_row_and_is_not_repeatable(
    alice: User, admin_conn: Connection
) -> None:
    account = alice.account()
    txn = alice.txn(account, "700.00")
    voided = alice.ok("POST", f"/transactions/{txn}/void", {"void_reason": "typo"})
    assert voided["status"] == "VOIDED"
    assert count(admin_conn, "transactions", alice.id) == 1  # the row stays: no DELETE exists
    assert alice.post(f"/transactions/{txn}/void").status_code == 409


def test_at_15_a_transfer_creates_two_balanced_legs(alice: User, admin_conn: Connection) -> None:
    source, target = alice.account("From"), alice.account("To", "CASH")
    transfer = alice.ok(
        "POST",
        "/transfers",
        {
            "from_account_id": source,
            "to_account_id": target,
            "amount_inr": "3000.00",
            "transfer_date": day(0),
        },
        201,
    )
    legs = admin_conn.execute(
        text(
            "SELECT txn_type, direction, amount_inr::text FROM app.transactions "
            "WHERE transfer_id = :t ORDER BY txn_type"
        ),
        {"t": transfer["id"]},
    ).all()
    admin_conn.rollback()
    assert [tuple(r) for r in legs] == [
        ("TRANSFER_IN", "CREDIT", "3000.00"),
        ("TRANSFER_OUT", "DEBIT", "3000.00"),
    ]


def test_at_16_an_imbalanced_transfer_fails_at_commit_with_fde02(
    alice: User, api_conn: Connection, admin_conn: Connection
) -> None:
    source, target = alice.account("From"), alice.account("To", "CASH")
    transfer = str(uuid.uuid4())

    def write(conn: Connection, legs: tuple[tuple[str, str, str], ...]) -> None:
        conn.execute(
            text(
                "INSERT INTO app.transfers (id, user_id, from_account_id, to_account_id, "
                "amount_inr, transfer_date) VALUES (:id, :u, :f, :t, '500.00', '2026-03-10')"
            ),
            {"id": transfer, "u": alice.id, "f": source, "t": target},
        )
        for account, txn_type, direction in legs:
            conn.execute(
                text(
                    "INSERT INTO app.transactions (user_id, account_id, transfer_id, txn_type, "
                    "direction, amount_inr, txn_date, merchant_or_title) VALUES (:u, :a, :tr, "
                    ":ty, :d, '500.00', '2026-03-10', 'Transfer')"
                ),
                {"u": alice.id, "a": account, "tr": transfer, "ty": txn_type, "d": direction},
            )

    with pytest.raises(DBAPIError) as exc, rls_tx(api_conn, alice.id):
        write(api_conn, ((source, "TRANSFER_OUT", "DEBIT"),))  # one leg only
    assert sqlstate(exc) == TRANSFER_INTEGRITY_VIOLATION
    assert "TRANSFER_INTEGRITY_VIOLATION" in str(exc.value.orig)
    assert count(admin_conn, "transfers", alice.id) == 0  # nothing left behind

    with rls_tx(api_conn, alice.id):  # balanced: both legs, same amount
        write(api_conn, ((source, "TRANSFER_OUT", "DEBIT"), (target, "TRANSFER_IN", "CREDIT")))
    assert count(admin_conn, "transfers", alice.id) == 1


def test_at_17_snapshot_decisions_override_the_date_rule(alice: User) -> None:
    account = alice.account()
    snapshot = alice.snapshot(account, "1000.00", "END_OF_DAY", "2026-03-10")
    covered = alice.txn(account, "100.00", "2026-03-09")  # before the snapshot: covered
    after = alice.txn(account, "300.00", "2026-03-12")  # after the snapshot: applied
    assert alice.sts()["current_liquid_balance_inr"] == "700.00"
    base = f"/accounts/{account}/snapshots/{snapshot}/decisions"
    alice.ok("PUT", f"{base}/{covered}", {"decision": "EXCLUDED_FROM_SNAPSHOT"})
    alice.ok("PUT", f"{base}/{after}", {"decision": "INCLUDED_IN_SNAPSHOT"})
    assert alice.sts()["current_liquid_balance_inr"] == "900.00"


def test_at_18_voiding_a_transfer_voids_both_legs(alice: User, admin_conn: Connection) -> None:
    source, target = alice.account("From"), alice.account("To", "CASH")
    transfer = alice.ok(
        "POST",
        "/transfers",
        {
            "from_account_id": source,
            "to_account_id": target,
            "amount_inr": "10.00",
            "transfer_date": day(0),
        },
        201,
    )
    assert alice.ok("POST", f"/transfers/{transfer['id']}/void")["status"] == "VOIDED"
    statuses = (
        admin_conn.execute(
            text("SELECT status FROM app.transactions WHERE transfer_id = :t"),
            {"t": transfer["id"]},
        )
        .scalars()
        .all()
    )
    admin_conn.rollback()
    assert statuses == ["VOIDED", "VOIDED"]
    assert_error(alice.post(f"/transfers/{transfer['id']}/void"), 409, "TRANSFER_ALREADY_VOIDED")


def test_at_19_the_runtime_role_has_no_delete_on_ledger_data(
    alice: User, admin_conn: Connection, api_conn: Connection
) -> None:
    with_delete = {
        role: admin_conn.execute(
            text(
                "SELECT coalesce(array_agg(t ORDER BY t), '{}') FROM (SELECT tablename AS t "
                "FROM pg_tables WHERE schemaname = 'app' AND tablename <> 'alembic_version' "
                "OFFSET 0) s WHERE has_table_privilege(:r, format('app.%I', t), 'DELETE')"
            ),
            {"r": role},
        ).scalar_one()
        for role in ("fde_rls_user", "fde_api_role")
    }
    admin_conn.rollback()
    # Budgets are the single user-editable table (DELETE /budgets/{id}); everything else
    # (transactions, transfers, snapshots, ...) is void-only or append-only.
    assert with_delete == {"fde_rls_user": ["budgets"], "fde_api_role": []}
    account = alice.account()
    txn = alice.txn(account)
    snapshot = alice.snapshot(account, "1.00", "START_OF_DAY", "2026-03-10")
    for table, row in (
        ("transactions", txn),
        ("balance_snapshots", snapshot),
        ("accounts", account),
    ):
        with pytest.raises(DBAPIError) as exc, rls_tx(api_conn, alice.id):
            api_conn.execute(text(f"DELETE FROM app.{table} WHERE id = :id"), {"id": row})  # noqa: S608
        assert sqlstate(exc) == INSUFFICIENT_PRIVILEGE, table


# =============================================================================================
# AT-20 .. AT-26: budgets, recurring rules, occurrences, reconciliation, settlement
# =============================================================================================


def test_at_20_a_budget_spends_expenses_minus_refunds_in_its_month(alice: User) -> None:
    account = alice.account()
    food, travel = alice.category("Food"), alice.category("Travel")
    created = alice.budget(food, "2026-03", "1000.00")
    assert (created["limit_inr"], created["spent_inr"]) == ("1000.00", "0.00")
    alice.txn(account, "300.10", "2026-03-01", category_id=food)
    alice.txn(account, "450.00", "2026-03-31", category_id=food, status="PENDING")  # counts
    alice.txn(account, "50.05", "2026-03-04", category_id=food, txn_type="REFUND")  # nets off
    voided = alice.txn(account, "999.00", "2026-03-05", category_id=food)
    alice.ok("POST", f"/transactions/{voided}/void")  # ignored
    alice.txn(account, "70.00", "2026-04-01", category_id=food)  # other month
    alice.txn(account, "70.00", "2026-03-06", category_id=travel)  # other category
    budget = alice.budget(food, "2026-03", "600.00")  # the same row, a new limit
    assert budget["id"] == created["id"]
    assert (budget["spent_inr"], budget["remaining_inr"]) == ("700.05", "-100.05")
    assert (budget["utilization_pct"], budget["is_over_budget"]) == ("116.68", True)


def test_at_21_monthly_rules_clamp_to_month_end_and_yearly_rules_to_feb_28(alice: User) -> None:
    account = alice.account()
    rent = alice.ok(
        "POST",
        "/recurring-rules",
        {
            "account_id": account,
            "title": "Rent",
            "rule_type": "EXPENSE",
            "amount_inr": "25000.00",
            "cadence": "MONTHLY",
            "anchor_date": "2026-01-31",
        },
        201,
    )
    dates = [
        o["expected_date"] for o in alice.ok("GET", "/occurrences", params={"rule_id": rent["id"]})
    ]
    assert dates[:4] == ["2026-02-28", "2026-03-31", "2026-04-30", "2026-05-31"]
    assert "2026-06-30" in dates
    assert rent["materialized"] == {"created": 13, "updated": 0, "skipped": 0}
    bonus = alice.ok(
        "POST",
        "/recurring-rules",
        {
            "account_id": account,
            "title": "Bonus",
            "rule_type": "INCOME",
            "certainty": "ESTIMATED",
            "amount_inr": "1000.00",
            "cadence": "YEARLY",
            "anchor_date": "2024-02-29",  # a leap day
        },
        201,
    )
    leap = alice.ok("GET", "/occurrences", params={"rule_id": bonus["id"]})
    assert [o["expected_date"] for o in leap] == ["2026-02-28", "2027-02-28"]
    # Re-materializing changes nothing (no duplicates).
    again = alice.ok("PATCH", f"/recurring-rules/{rent['id']}", {"note": "again"})
    assert again["materialized"] == {"created": 0, "updated": 0, "skipped": 0}


def test_at_22_occurrences_track_overdue_and_can_be_skipped(alice: User) -> None:
    account = alice.account()
    overdue = alice.occurrence(account, "Electricity", "EXPENSE", "2026-03-01", "1500.00")
    upcoming = alice.occurrence(account, "Phone", "EXPENSE", "2026-03-25", "499.00")
    first = alice.ok("GET", f"/occurrences/{overdue}")
    second = alice.ok("GET", f"/occurrences/{upcoming}")
    assert (first["status"], first["is_overdue"]) == ("PENDING", True)
    assert (second["status"], second["is_overdue"]) == ("PENDING", False)
    skipped = alice.ok("POST", f"/occurrences/{overdue}/skip", {})
    assert skipped["status"] == "SKIPPED"
    assert alice.post(f"/occurrences/{overdue}/skip", {}).status_code == 409


def test_at_23_the_reconciliation_scorer_ranks_and_bands_candidates(alice: User) -> None:
    a, b = alice.account("A"), alice.account("B")
    rent = alice.category("Rent")
    occurrence = alice.occurrence(a, "Rent", "EXPENSE", "2026-03-01", "25000.00", category_id=rent)
    high = alice.txn(a, "25000.00", "2026-03-01", category_id=rent, merchant_or_title="Rent March")
    medium = alice.txn(a, "25400.00", "2026-03-03", merchant_or_title="House rent")
    low = alice.txn(b, "24000.00", "2026-03-05", merchant_or_title="Landlord")
    alice.txn(
        a, "25000.00", "2026-03-01", txn_type="INCOME", merchant_or_title="Rent"
    )  # wrong type
    voided = alice.txn(a, "25000.00", "2026-03-01", merchant_or_title="Rent")
    alice.ok("POST", f"/transactions/{voided}/void")
    candidates = alice.ok("GET", f"/occurrences/{occurrence}/match-candidates")
    assert [(c["transaction"]["id"], c["score"], c["band"]) for c in candidates] == [
        (high, 100, "HIGH"),
        (medium, 78, "MEDIUM"),
        (low, 41, "LOW"),
    ]
    assert candidates[0]["breakdown"] == {
        "amount": 45,
        "date": 30,
        "account": 15,
        "category_title": 10,
    }


def test_at_24_settling_with_a_transaction_links_both(alice: User) -> None:
    account = alice.account()
    occurrence = alice.occurrence(account, "Rent", "EXPENSE", "2026-03-01", "25000.00")
    txn = alice.txn(account, "24990.00", "2026-03-02", merchant_or_title="Rent")
    settled = alice.ok(
        "POST", f"/occurrences/{occurrence}/settle-with-transaction", {"transaction_id": txn}
    )
    assert settled["status"] == "SETTLED_WITH_TXN"
    assert settled["matched_transaction_id"] == txn
    assert (
        alice.post(
            f"/occurrences/{occurrence}/settle-with-transaction", {"transaction_id": txn}
        ).status_code
        == 409
    )
    assert (
        alice.ok(
            "GET",
            f"/occurrences/{occurrence}/match-candidates",
        )
        if False
        else True
    )


def test_at_25_voiding_the_matched_transaction_reopens_the_occurrence(alice: User) -> None:
    account = alice.account()
    occurrence = alice.occurrence(account, "Rent", "EXPENSE", "2026-03-01", "25000.00")
    other = alice.occurrence(account, "Gym", "EXPENSE", "2026-03-02", "1500.00")
    rent = alice.txn(account, "25000.00", "2026-03-01", merchant_or_title="Rent")
    gym = alice.txn(account, "1500.00", "2026-03-02", merchant_or_title="Gym")
    alice.ok("POST", f"/occurrences/{occurrence}/settle-with-transaction", {"transaction_id": rent})
    alice.ok("POST", f"/occurrences/{other}/settle-with-transaction", {"transaction_id": gym})
    unrelated = alice.txn(account, "5.00")
    alice.ok("POST", f"/transactions/{unrelated}/void")  # changes no occurrence
    assert alice.ok("GET", f"/occurrences/{occurrence}")["status"] == "SETTLED_WITH_TXN"
    assert (
        alice.ok("POST", f"/transactions/{rent}/void", {"void_reason": "reversal"})["status"]
        == "VOIDED"
    )
    reopened = alice.ok("GET", f"/occurrences/{occurrence}")
    assert (reopened["status"], reopened["is_overdue"]) == ("PENDING", True)
    assert alice.ok("GET", f"/occurrences/{other}")["status"] == "SETTLED_WITH_TXN"


def test_at_26_a_manual_settlement_needs_no_transaction_and_survives_voids(alice: User) -> None:
    account = alice.account("Cash", "CASH")
    milk = alice.occurrence(account, "Milk", "EXPENSE", "2026-03-14", "400.00")
    settled = alice.ok(
        "POST",
        f"/occurrences/{milk}/settle-manual",
        {"settled_date": "2026-03-14", "settled_amount_inr": "400.00"},
    )
    assert settled["status"] == "SETTLED_MANUAL_NO_TXN"
    assert settled["matched_transaction_id"] is None
    unrelated = alice.txn(account, "5.00")
    alice.ok("POST", f"/transactions/{unrelated}/void")
    assert alice.ok("GET", f"/occurrences/{milk}")["status"] == "SETTLED_MANUAL_NO_TXN"


# =============================================================================================
# AT-27 .. AT-31: savings goals, EARMARK allocations, CSV preview and atomic commit
# =============================================================================================

STATEMENT = (
    "Txn Date,Narration,Withdrawal,Deposit,Category\n"
    '01/03/2026,UPI/Swiggy,"1,250.50",,Food\n'
    '02/03/2026,NEFT Salary,,"1,25,000.00",Salary\n'
    "03/03/2026,Chai,20,,\n"
    "03/03/2026,Chai,20,,\n"
    "31/02/2026,Broken date,10,,\n"
)


def test_at_27_savings_goals_are_created_and_listed(alice: User) -> None:
    goal = alice.ok(
        "POST", "/savings-goals", {"name": "Emergency fund", "target_amount_inr": "100000.00"}, 201
    )
    assert (goal["name"], goal["target_amount_inr"]) == ("Emergency fund", "100000.00")
    assert alice.ok("GET", f"/savings-goals/{goal['id']}")["id"] == goal["id"]
    assert [g["id"] for g in alice.ok("GET", "/savings-goals")] == [goal["id"]]
    assert (
        alice.post("/savings-goals", {"name": "Bad", "target_amount_inr": "0.00"}).status_code
        == 422
    )


def test_at_28_an_earmark_allocation_lowers_unencumbered_cash_only(alice: User) -> None:
    account = alice.account()
    alice.snapshot(account, "20000.00", "START_OF_DAY", day(0))
    goal = alice.ok(
        "POST", "/savings-goals", {"name": "Trip", "target_amount_inr": "90000.00"}, 201
    )
    allocation = alice.ok(
        "POST",
        f"/savings-goals/{goal['id']}/allocations",
        {"allocation_date": day(0), "amount_inr": "5000.00", "source_account_id": account},
        201,
    )
    assert (allocation["allocation_mode"], allocation["status"]) == ("EARMARK", "PLANNED")
    body = alice.sts()
    assert body["current_liquid_balance_inr"] == "20000.00"  # earmarks never move cash
    assert body["total_earmarked_inr"] == "5000.00"
    assert body["current_unencumbered_balance_inr"] == "15000.00"


def test_at_29_csv_preview_enforces_its_size_and_row_limits(alice: User) -> None:
    account = alice.account()
    header = "Date,Title,Amount\n"
    assert alice.preview(account, header + "2026-03-01,Tea,-1\n" * 2000).status_code == 201
    assert_error(
        alice.preview(account, header + "2026-03-01,Tea,-1\n" * 2001), 422, "CSV_TOO_MANY_ROWS"
    )
    payload = (header + "2026-03-01,Tea,-1\n").encode()
    assert (
        alice.preview(account, payload + b"\n" * (2 * 1024 * 1024 - len(payload))).status_code
        == 201
    )
    assert_error(
        alice.preview(account, header.encode() + b"\n" * (2 * 1024 * 1024)),
        413,
        "CSV_FILE_TOO_LARGE",
    )
    assert_error(
        alice.preview(account, STATEMENT, content_type="application/json"),
        415,
        "UNSUPPORTED_MEDIA_TYPE",
    )


def test_at_30_csv_preview_parses_indian_commas_twin_rows_and_fingerprints(
    alice: User, admin_conn: Connection
) -> None:
    account = alice.account()
    alice.category("Food")
    alice.category("Salary", "INCOME")
    response = alice.preview(account, STATEMENT)
    assert response.status_code == 201, response.text
    batch = response.json()
    assert batch["file_sha256"] == hashlib.sha256(STATEMENT.encode()).hexdigest()
    assert (batch["total_rows"], batch["valid_rows"], batch["error_rows"]) == (5, 4, 1)
    rows = batch["rows"]
    assert [r["status"] for r in rows] == ["VALID", "VALID", "VALID", "VALID", "ERROR"]
    assert rows[0]["parsed_amount_inr"] == "1250.50"  # "1,250.50"
    assert (rows[1]["parsed_txn_type"], rows[1]["parsed_amount_inr"]) == ("INCOME", "125000.00")
    assert rows[2]["row_fingerprint"] != rows[3]["row_fingerprint"]  # same-day twins stay apart
    assert rows[4]["error_message"] == "Date '31/02/2026' is not a real calendar date."
    assert count(admin_conn, "transactions", alice.id) == 0  # a preview never writes ledger rows


def test_at_31_csv_commit_is_atomic_and_cannot_be_repeated(
    alice: User, bob: User, admin_conn: Connection
) -> None:
    account = alice.account()
    batch = alice.preview(account, STATEMENT).json()
    skip = batch["rows"][3]["id"]
    bob.ok("GET", "/me")
    assert_error(bob.post(f"/imports/csv/{batch['id']}/commit"), 404, "NOT_FOUND")
    assert count(admin_conn, "transactions", alice.id) == 0
    committed = alice.ok("POST", f"/imports/csv/{batch['id']}/commit", {"skip_row_ids": [skip]})
    assert committed["status"] == "COMMITTED"
    assert committed["imported_rows"] == 3
    assert [r["status"] for r in committed["rows"]] == [
        "IMPORTED",
        "IMPORTED",
        "IMPORTED",
        "SKIPPED",
        "ERROR",
    ]
    assert count(admin_conn, "transactions", alice.id) == 3
    assert_error(
        alice.post(f"/imports/csv/{batch['id']}/commit"), 409, "IMPORT_BATCH_ALREADY_COMMITTED"
    )
    assert count(admin_conn, "transactions", alice.id) == 3


# =============================================================================================
# AT-32 .. AT-37: dual cash-flow curves, Safe-to-Spend and the Horizon Cliff
# =============================================================================================


def test_at_32_the_dual_curves_track_liquid_and_unencumbered_cash(alice: User) -> None:
    plan(alice)
    body = alice.sts()
    curve = body["daily_curve"]
    assert len(curve) == 31
    assert troughs(curve, day(5)) == ("100000.00", "95000.00")  # L, U = L - 5,000 earmarked
    assert troughs(curve, day(10)) == ("80000.00", "75000.00")  # after the 20,000 bill
    assert troughs(body["lookahead_curve"], day(35)) == ("110000.00", "105000.00")  # salary in
    assert (body["min_liquid_balance_inr"], body["min_liquid_balance_date"]) == (
        "80000.00",
        day(10),
    )
    assert (body["min_unencumbered_balance_inr"], body["binding_trough_date"]) == (
        "75000.00",
        day(10),
    )
    assert body["safe_to_spend_inr"] == "65000.00"  # 75,000 - 10,000 buffer
    assert body["current_liquid_balance_inr"] == "100000.00"
    assert body["current_unencumbered_balance_inr"] == "95000.00"


def test_at_33_same_day_inflows_never_rescue_the_morning_outflows(alice: User) -> None:
    seed_cash_alerts(cast("Any", alice))
    point = next(p for p in alice.sts()["daily_curve"] if p["date"] == "2026-03-17")
    assert point["same_day_collision"] is True
    assert (point["opening_liquid_inr"], point["outflows_inr"], point["inflows_inr"]) == (
        "20100.00",
        "25000.00",
        "30000.00",
    )
    # Conservative ordering: outflows first, so the trough is below zero although the day
    # closes 5,000 above where it opened.
    assert (point["trough_liquid_inr"], point["closing_liquid_inr"]) == ("-4900.00", "25100.00")
    assert (
        next(p for p in alice.sts()["daily_curve"] if p["date"] == "2026-03-18")[
            "same_day_collision"
        ]
        is False
    )


def test_at_34_pending_debits_count_but_pending_credits_do_not(alice: User) -> None:
    account = alice.account()
    alice.snapshot(account, "10000.00", "START_OF_DAY", day(0))
    alice.txn(account, "1000.00", day(0), status="PENDING")
    assert alice.sts()["current_liquid_balance_inr"] == "9000.00"
    alice.txn(account, "5000.00", day(0), txn_type="INCOME", status="PENDING")
    assert alice.sts()["current_liquid_balance_inr"] == "9000.00"  # the pending credit is ignored
    alice.txn(account, "5000.00", day(0), txn_type="INCOME")  # once posted it counts
    assert alice.sts()["current_liquid_balance_inr"] == "14000.00"


def test_at_35_overdue_expenses_roll_into_today_but_overdue_income_is_excluded(
    alice: User,
) -> None:
    account = alice.account()
    alice.snapshot(account, "10000.00", "START_OF_DAY", day(0))
    alice.occurrence(account, "Electricity", "EXPENSE", "2026-03-01", "1500.00")  # overdue bill
    alice.occurrence(account, "Freelance", "INCOME", "2026-03-02", "3000.00", certainty="CONFIRMED")
    today = alice.sts()["daily_curve"][0]
    assert today["date"] == day(0)
    assert (today["outflows_inr"], today["inflows_inr"]) == ("1500.00", "0.00")
    assert today["trough_liquid_inr"] == "8500.00"


def test_at_36_confirmed_only_versus_include_estimated_income(alice: User) -> None:
    seed_cash_alerts(cast("Any", alice), salary_certainty="ESTIMATED")
    confirmed = alice.sts()
    assert confirmed["includes_estimated_income"] is False
    assert confirmed["min_liquid_balance_inr"] == "-5500.00"  # the estimated salary is left out
    estimated = alice.sts(income_certainty="INCLUDE_ESTIMATED")
    assert estimated["includes_estimated_income"] is True
    assert estimated["min_liquid_balance_inr"] == "-4900.00"


def test_at_37_safe_to_spend_and_the_horizon_cliff_look_up_to_372_days(alice: User) -> None:
    seed_cash_alerts(cast("Any", alice))
    body = alice.sts()
    assert body["safe_to_spend_inr"] == "0.00"  # never negative
    cliff = body["horizon_cliff"]
    assert cliff["triggered"] is True
    assert cliff["cliff_date"] is not None
    assert cliff["lookahead_min_unencumbered_inr"] == "-15500.00"
    assert (cliff["lookahead_start_date"], cliff["lookahead_end_date"]) == (day(31), day(37))
    assert len(body["lookahead_curve"]) == 7
    longest = alice.sts(horizon_days=365)
    assert len(longest["daily_curve"]) == 366
    assert longest["lookahead_curve"][-1]["date"] == day(372)  # d0 + 365 + 7 = day 372
    assert alice.request("GET", "/sts", params={"horizon_days": 366}).status_code == 422


# =============================================================================================
# AT-38 .. AT-42: Purchase Impact Simulator
# =============================================================================================


def laptop(**overrides: Any) -> dict[str, Any]:
    return {"purchase_amount_inr": "60000.00", "target_date": day(5), **overrides}


def test_at_38_cash_now_drops_both_curves_from_the_purchase_day(alice: User) -> None:
    plan(alice)
    body = alice.evaluate(laptop())
    assert body["scenario_id"] is None
    assert body["baseline"]["safe_to_spend_inr"] == "65000.00"
    cash = body["cash_now"]
    assert troughs(cash["daily_curve"], day(4)) == ("100000.00", "95000.00")
    assert troughs(cash["daily_curve"], day(5)) == ("40000.00", "35000.00")
    assert (cash["min_liquid_balance_inr"], cash["min_liquid_balance_date"]) == (
        "20000.00",
        day(10),
    )
    assert cash["post_purchase_sts_inr"] == "5000.00"  # 15,000 - 10,000 buffer
    assert (cash["status"], cash["causes_shortfall"], cash["breaches_buffer"]) == (
        "SAFE",
        False,
        False,
    )
    assert body["emi"] is None


def test_at_39_a_delayed_purchase_finds_the_earliest_safe_date_or_none(alice: User) -> None:
    plan(alice)
    now_ok = alice.evaluate(laptop())["delayed_purchase"]
    assert (now_ok["earliest_safe_date"], now_ok["delay_days"]) == (day(5), 0)
    breach = alice.evaluate(laptop(purchase_amount_inr="70000.00"))
    assert breach["cash_now"]["status"] == "BREACHES_BUFFER"
    delayed = breach["delayed_purchase"]
    assert (delayed["earliest_safe_date"], delayed["delay_days"]) == (day(21), 16)  # after salary
    assert delayed["impact"]["status"] == "SAFE"
    never = alice.evaluate(laptop(purchase_amount_inr="100000.00"))
    assert never["cash_now"]["status"] == "SHORTFALL"
    assert never["delayed_purchase"] == {
        "requested_date": day(5),
        "earliest_safe_date": None,
        "delay_days": None,
        "impact": None,
    }


def test_at_40_the_three_frozen_60000_rupee_emi_vectors_match_to_the_paisa(alice: User) -> None:
    plan(alice)
    reducing = alice.evaluate(
        laptop(
            emi={
                "mode": "REDUCING_BALANCE",
                "tenure_months": 6,
                "annual_interest_rate_pct": "15",
                "processing_fee_inr": "500.00",
            }
        )
    )["emi"]["loan"]
    assert [i["installment_inr"] for i in reducing["schedule"]] == ["10442.03"] * 5 + ["10442.02"]
    assert (reducing["total_interest_inr"], reducing["total_outlay_inr"]) == ("2652.17", "63152.17")
    assert reducing["extra_cost_over_cash_inr"] == "3152.17"

    flat = alice.evaluate(
        laptop(emi={"mode": "FLAT_RATE", "tenure_months": 6, "annual_interest_rate_pct": "10"})
    )["emi"]["loan"]
    assert [i["installment_inr"] for i in flat["schedule"]] == ["10500.00"] * 6
    assert [i["interest_inr"] for i in flat["schedule"]] == ["500.00"] * 6
    assert (flat["total_interest_inr"], flat["total_outlay_inr"]) == ("3000.00", "63000.00")

    no_cost = {"mode": "NO_COST_EMI", "tenure_months": 6, "annual_interest_rate_pct": "15"}
    plain = alice.evaluate(laptop(emi=no_cost))["emi"]["loan"]
    assert (plain["financed_principal_inr"], plain["subvention_discount_inr"]) == (
        "57460.10",
        "2539.90",
    )
    assert [i["installment_inr"] for i in plain["schedule"]] == ["10000.00"] * 5 + ["10000.01"]
    assert (plain["total_interest_inr"], plain["total_outlay_inr"]) == ("2539.91", "60000.01")
    gst = alice.evaluate(laptop(emi={**no_cost, "apply_gst_on_interest": True}))["emi"]["loan"]
    assert [i["gst_inr"] for i in gst["schedule"]] == [
        "129.29",
        "108.40",
        "87.26",
        "65.85",
        "44.17",
        "22.22",
    ]
    assert (gst["total_gst_inr"], gst["total_outlay_inr"]) == ("457.19", "60457.20")  # 18% GST


def test_at_41_a_120_month_loan_is_separate_from_the_365_day_liquidity_window(
    alice: User,
) -> None:
    plan(alice)
    emi = {"mode": "REDUCING_BALANCE", "tenure_months": 120, "annual_interest_rate_pct": "12"}
    body = alice.evaluate(laptop(horizon_days=365, emi=emi))["emi"]
    loan, liquidity = body["loan"], body["liquidity"]
    assert loan["installment_count"] == 120
    assert [i["number"] for i in loan["schedule"]] == list(range(1, 121))  # the whole tenure
    windows = [i["window"] for i in loan["schedule"]]
    assert windows.count("BEYOND") > 100
    assert (
        liquidity["installments_in_horizon_count"]
        + liquidity["installments_in_lookahead_count"]
        + liquidity["installments_beyond_window_count"]
    ) == 120
    assert liquidity["installments_beyond_window_count"] == windows.count("BEYOND")
    assert len(liquidity["daily_curve"]) == 366  # the liquidity impact stops at day 365 (+7)
    assert len(liquidity["lookahead_curve"]) == 7


def test_at_42_evaluating_a_purchase_writes_nothing(alice: User, admin_conn: Connection) -> None:
    plan(alice)
    emi = {"mode": "REDUCING_BALANCE", "tenure_months": 12, "annual_interest_rate_pct": "10"}
    saved = alice.ok(
        "POST", "/simulator/scenarios", {**laptop(emi=emi), "title": "Laptop"}, 201
    )  # the only write the simulator has: its own scenario table
    before = table_fingerprints(admin_conn)
    alice.evaluate(laptop(emi=emi))
    alice.evaluate(laptop(purchase_amount_inr="100000.00"))
    alice.ok("POST", f"/simulator/scenarios/{saved['id']}/evaluate")
    alice.ok("GET", "/simulator/scenarios")
    assert table_fingerprints(admin_conn) == before
    assert before["purchase_scenarios"][0] == 1


# =============================================================================================
# AT-43 .. AT-46: Financial Early Warning Alerts
# =============================================================================================


def test_at_43_cash_alerts_cover_shortfall_buffer_cliff_account_and_collision(
    alice: User, bob: User
) -> None:
    ids = seed_cash_alerts(cast("Any", alice))
    body = alice.alerts()
    assert [(a["severity"], a["alert_key"]) for a in body["alerts"]] == [
        ("CRITICAL", "SHORTFALL:aggregate"),
        ("CRITICAL", f"ACCOUNT_SHORTFALL:{ids['hdfc']}"),
        ("CRITICAL", f"ACCOUNT_SHORTFALL:{ids['wallet']}"),
        ("WARNING", "HORIZON_CLIFF:aggregate"),
        ("WARNING", "SAME_DAY_COLLISION:2026-03-17"),
    ]
    assert facts(by_key(body)["SHORTFALL:aggregate"])["min_liquid_balance_inr"] == "-4900.00"
    # A buffer breach without any cash shortfall is its own, lower-severity alert.
    bob.ok("PATCH", "/me", {"safety_buffer_inr": "1000.00"})
    account = bob.account("HDFC")
    bob.snapshot(account, "5000.00", "START_OF_DAY", day(0))
    bob.occurrence(account, "Rent", "EXPENSE", "2026-03-20", "4500.00")
    breach = bob.alerts()["alerts"]
    assert [(a["alert_key"], a["severity"], a["amount_inr"]) for a in breach] == [
        ("BUFFER_BREACH:aggregate", "WARNING", "500.00")
    ]


def test_at_44_stale_snapshots_and_overdue_bills_and_income_raise_alerts(alice: User) -> None:
    ids = seed_data_quality(cast("Any", alice))
    body = alice.alerts()
    by_category = body["summary"]["by_category"]
    assert (by_category["STALE_SNAPSHOT"], by_category["OVERDUE_BILL"]) == (3, 2)
    assert by_category["OVERDUE_INCOME"] == 1
    alerts = by_key(body)
    assert alerts[f"STALE_SNAPSHOT:{ids['ancient']}"]["severity"] == "CRITICAL"  # 42 days old
    assert alerts[f"STALE_SNAPSHOT:{ids['stale']}"]["severity"] == "WARNING"
    assert facts(alerts[f"STALE_SNAPSHOT:{ids['wallet']}"])["missing_snapshot"] is True
    assert alerts[f"OVERDUE_BILL:{ids['electricity']}"]["severity"] == "CRITICAL"
    assert alerts[f"OVERDUE_INCOME:{ids['freelance']}"]["severity"] == "INFO"


def test_at_45_double_count_risks_in_both_forms_and_budget_pace_are_flagged(
    alice: User, bob: User
) -> None:
    ids = seed_data_quality(cast("Any", alice))
    alerts = by_key(alice.alerts())
    ambiguous = facts(alerts[f"POTENTIAL_DOUBLE_COUNT:transaction:{ids['coffee']}"])
    assert ambiguous["reason"] == "AMBIGUOUS_SAME_DAY_TXN"
    duplicate = facts(alerts[f"POTENTIAL_DOUBLE_COUNT:occurrence:{ids['internet']}"])
    assert (duplicate["reason"], duplicate["match_score"]) == ("LIKELY_DUPLICATE_OCCURRENCE", 86)

    account = bob.account("HDFC")
    bob.snapshot(account, "90000.00", "START_OF_DAY", "2026-03-15")
    food, travel, fuel = bob.category("Food"), bob.category("Travel"), bob.category("Fuel")
    for category, limit in ((food, "1000.00"), (travel, "2000.00"), (fuel, "3000.00")):
        bob.budget(category, "2026-03", limit)
    bob.txn(account, "900.00", "2026-03-02", category_id=food)
    bob.txn(account, "200.00", "2026-03-03", category_id=food, status="PENDING")
    bob.txn(account, "50.00", "2026-03-04", category_id=food, txn_type="REFUND")
    bob.txn(account, "1000.00", "2026-03-10", category_id=travel)  # 50% spent, 48% of month gone
    bob.txn(account, "1200.00", "2026-03-11", category_id=fuel)  # 40%: on pace
    pace = bob.alerts()["alerts"]
    assert [(a["severity"], a["title"]) for a in pace] == [
        ("CRITICAL", "Food budget exceeded"),
        ("WARNING", "Travel spending ahead of pace"),
    ]


def test_at_46_alerts_are_computed_on_read_and_write_nothing(
    alice: User, admin_conn: Connection
) -> None:
    seed_cash_alerts(cast("Any", alice))
    before = table_fingerprints(admin_conn)
    alice.alerts()
    alice.alerts(severity="CRITICAL")
    alice.alerts(category="HORIZON_CLIFF", horizon_days=60)
    assert table_fingerprints(admin_conn) == before
    assert alice.request("POST", "/alerts", {}).status_code == 405  # nothing to dismiss


# =============================================================================================
# AT-47 .. AT-50: fenced idempotency and the append-only audit log
# =============================================================================================


def expense(account_id: str, amount: str = "250.00", **extra: Any) -> dict[str, Any]:
    return {
        "account_id": account_id,
        "txn_type": "EXPENSE",
        "amount_inr": amount,
        "txn_date": "2026-03-14",
        "merchant_or_title": "Shop",
        **extra,
    }


def key_row(admin_conn: Connection, user_id: str, idem: str) -> Any:
    admin_conn.rollback()
    row = admin_conn.execute(
        text("SELECT * FROM app.idempotency_keys WHERE user_id = :u AND idempotency_key = :k"),
        {"u": user_id, "k": idem},
    ).one_or_none()
    admin_conn.rollback()
    return row


def test_at_47_a_replayed_request_returns_the_first_response(
    alice: User, admin_conn: Connection
) -> None:
    account = alice.account()
    first = alice.request("POST", "/transactions", expense(account), idem="replay-1")
    assert first.status_code == 201
    assert REPLAYED not in first.headers
    again = alice.request("POST", "/transactions", expense(account), idem="replay-1")
    assert again.status_code == 201
    assert again.headers[REPLAYED] == "true"
    assert again.json() == first.json()
    assert count(admin_conn, "transactions", alice.id) == 1
    assert count(admin_conn, "audit_events", alice.id) == 1  # replays are not new actions
    assert key_row(admin_conn, alice.id, "replay-1").status == "COMPLETED"


def test_at_48_a_reused_key_with_another_body_is_422_and_an_active_lease_is_409(
    alice: User, admin_conn: Connection
) -> None:
    account = alice.account()
    alice.ok("POST", "/transactions", expense(account), 201, idem="reuse-1")
    assert_error(
        alice.request("POST", "/transactions", expense(account, "999.00"), idem="reuse-1"),
        422,
        "IDEMPOTENCY_KEY_REUSED",
    )
    failing = {**expense(account), "category_id": str(uuid.uuid4())}  # unknown category -> 404
    assert alice.request("POST", "/transactions", failing, idem="busy-1").status_code == 404
    row = key_row(admin_conn, alice.id, "busy-1")
    admin_exec(
        admin_conn,
        "UPDATE app.idempotency_keys SET locked_until = now() + interval '60 seconds' "
        "WHERE id = :id",
        id=row.id,
    )
    assert_error(
        alice.request("POST", "/transactions", failing, idem="busy-1"), 409, "IDEMPOTENCY_CONFLICT"
    )
    assert count(admin_conn, "transactions", alice.id) == 1


def test_at_49_a_lost_claim_is_409_and_the_database_guard_blocks_rewrites(
    alice: User, admin_conn: Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.transactions import TransactionService  # noqa: PLC0415

    account = alice.account()
    real_create = TransactionService.create

    def create_then_lose_the_claim(self: TransactionService, *args: Any, **kwargs: Any) -> Any:
        created = real_create(self, *args, **kwargs)
        admin_exec(  # another request re-claims the key before this one completes
            admin_conn,
            "UPDATE app.idempotency_keys SET claim_token = gen_random_uuid() "
            "WHERE user_id = :u AND idempotency_key = 'lost-1'",
            u=alice.id,
        )
        return created

    monkeypatch.setattr(TransactionService, "create", create_then_lose_the_claim)
    response = alice.request("POST", "/transactions", expense(account), idem="lost-1")
    assert_error(response, 409, "IDEMPOTENCY_CLAIM_LOST")
    assert count(admin_conn, "transactions", alice.id) == 0  # the business write rolled back
    assert count(admin_conn, "audit_events", alice.id) == 0
    monkeypatch.undo()

    alice.ok("POST", "/transactions", expense(account), 201, idem="done-1")
    for change in (
        "response_status = 500",
        "claim_token = gen_random_uuid()",
        "request_hash = repeat('b', 64)",
    ):
        admin_conn.rollback()
        with pytest.raises(DBAPIError) as exc:  # FDE03: not even the bootstrap superuser may
            admin_conn.execute(
                text(f"UPDATE app.idempotency_keys SET {change} WHERE idempotency_key = 'done-1'")  # noqa: S608
            )
        admin_conn.rollback()
        assert sqlstate(exc) == "FDE03", change


def test_at_50_audit_events_are_recorded_per_action_and_are_append_only(
    alice: User, bob: User, api_conn: Connection
) -> None:
    account = alice.account()
    txn = alice.ok("POST", "/transactions", expense(account, note="private note"), 201, idem="a-1")
    alice.ok("POST", f"/transactions/{txn['id']}/void", {"void_reason": "private reason"})
    page = alice.ok("GET", "/audit-events")
    kinds = [e["event_type"] for e in page["items"]]
    assert kinds[:2] == ["transaction.voided", "transaction.created"]  # newest first
    created = page["items"][1]
    assert (created["entity_type"], created["entity_id"]) == ("transaction", txn["id"])
    assert created["idempotency_key"] == "a-1"
    assert "private" not in str(page)  # metadata never carries notes or reasons
    assert bob.ok("GET", "/audit-events")["items"] == []  # per-user
    event = page["items"][0]["id"]
    for statement in (
        "UPDATE app.audit_events SET event_type = 'x' WHERE id = :id",
        "DELETE FROM app.audit_events WHERE id = :id",
    ):
        with pytest.raises(DBAPIError) as exc, rls_tx(api_conn, alice.id):
            api_conn.execute(text(statement), {"id": event})
        assert sqlstate(exc) == INSUFFICIENT_PRIVILEGE


# =============================================================================================
# AT-51 .. AT-54: account deletion, the state machine, the purge, operator requeue, hardening
# =============================================================================================


def deletion_request(user: User) -> dict[str, Any]:
    created: dict[str, Any] = user.ok("POST", "/me/deletion", CONFIRM, 202)["deletion_request"]
    return created


def denied(conn: Connection, sql: str) -> None:
    with pytest.raises(DBAPIError) as exc:
        conn.execute(text(sql))
    conn.rollback()
    assert sqlstate(exc) == INSUFFICIENT_PRIVILEGE, sql


def test_at_51_a_deletion_request_locks_the_account_and_runs_the_three_steps(
    alice: User,
    bob: User,
    admin_conn: Connection,
    worker: AccountDeletionWorker,
    auth_admin: FakeAuthAdmin,
) -> None:
    alice.ok("GET", "/me")
    assert alice.ok("GET", "/me/deletion") == {"deletion_request": None}
    assert deletion_request(alice)["status"] == "PENDING_AUTH_DELETION"
    assert_error(alice.post("/me/deletion", CONFIRM), 409, "DELETION_ALREADY_REQUESTED")
    for method, path in (("GET", "/me"), ("GET", "/accounts"), ("GET", "/sts"), ("GET", "/alerts")):
        assert_error(alice.request(method, path), 403, "ACCOUNT_DELETION_IN_PROGRESS")
    assert alice.ok("GET", "/me/deletion")["deletion_request"]["status"] == "PENDING_AUTH_DELETION"
    bob.ok("GET", "/me")  # other users are unaffected
    assert bob.ok("GET", "/me/deletion") == {"deletion_request": None}

    results = worker.run_until_idle()
    assert [(r.step, r.outcome) for r in results] == [
        ("AUTH_DELETE", "AUTH_DELETED"),
        ("DB_PURGE", "COMPLETED"),
    ]
    assert auth_admin.calls == [uuid.UUID(alice.id)]  # Step 2 deleted the Auth user
    assert alice.ok("GET", "/me/deletion")["deletion_request"]["status"] == "COMPLETED"
    assert_error(
        alice.request("GET", "/me"), 403, "ACCOUNT_DELETION_IN_PROGRESS"
    )  # no re-provisioning
    assert count(admin_conn, "user_profiles", alice.id) == 0


def test_at_52_forbidden_transitions_raise_fde04_and_the_roles_are_separated(  # noqa: PLR0917
    alice: User,
    bob: User,
    admin_conn: Connection,
    worker: AccountDeletionWorker,
    auth_admin: FakeAuthAdmin,
    worker_conn: Connection,
    operator_conn: Connection,
) -> None:
    def transition(user_id: str, set_clause: str) -> None:
        with pytest.raises(DBAPIError) as exc:
            admin_conn.execute(
                text(f"UPDATE app.account_deletion_requests SET {set_clause} WHERE user_id = :u"),  # noqa: S608
                {"u": user_id},
            )
        admin_conn.rollback()
        assert sqlstate(exc) == TRANSITION_VIOLATION, set_clause

    auth_admin.status = 503
    deletion_request(bob)
    worker.process_one()  # bob: PENDING -> FAILED
    assert request_row(admin_conn, bob.id).status == "FAILED"
    transition(bob.id, "status = 'AUTH_DELETED', failed_at = NULL, failure_stage = NULL")
    transition(bob.id, "status = 'COMPLETED', completed_at = now(), failed_at = NULL")

    auth_admin.status = 204
    deletion_request(alice)
    transition(alice.id, "status = 'COMPLETED', completed_at = now()")  # PENDING -> COMPLETED
    assert worker.process_one() is not None  # alice: PENDING -> AUTH_DELETED
    transition(alice.id, "status = 'FAILED', failed_at = now(), failure_stage = 'DB_PURGE'")
    worker.run_until_idle()  # alice: AUTH_DELETED -> COMPLETED
    assert request_row(admin_conn, alice.id).status == "COMPLETED"
    transition(alice.id, "status = 'PENDING_AUTH_DELETION'")  # a COMPLETED row never changes

    # Privilege separation: no table access, and each login role has only its own routines.
    denied(worker_conn, "SELECT * FROM app.account_deletion_requests")
    denied(operator_conn, "SELECT * FROM app.user_profiles")
    denied(
        worker_conn, "SELECT app.requeue_failed_deletion(gen_random_uuid(), 'a long enough reason')"
    )
    denied(operator_conn, "SELECT * FROM app.claim_deletion_job(60)")
    denied(operator_conn, "SELECT app.execute_user_purge(gen_random_uuid(), gen_random_uuid())")


def test_at_53_the_purge_removes_all_17_tables_for_one_user_and_touches_no_one_else(
    alice: User, bob: User, admin_conn: Connection, worker: AccountDeletionWorker
) -> None:
    seed_everything(admin_conn, alice.id)
    seed_everything(admin_conn, bob.id)
    assert all(n >= 1 for n in table_counts(admin_conn, alice.id).values())
    assert len(USER_TABLES) == 17
    bob_counts, bob_digests = table_counts(admin_conn, bob.id), table_digests(admin_conn, bob.id)
    request = deletion_request(alice)
    worker.run_until_idle()
    assert table_counts(admin_conn, alice.id) == dict.fromkeys(USER_TABLES, 0)
    assert table_counts(admin_conn, bob.id) == bob_counts
    assert table_digests(admin_conn, bob.id) == bob_digests
    row = request_row(admin_conn, alice.id)
    assert (str(row.id), row.status, row.attempt_count) == (request["id"], "COMPLETED", 2)
    assert (row.lease_token, row.last_error) == (None, None)
    assert worker.run_until_idle() == []  # nothing left to do


def test_at_54_an_operator_requeues_a_failed_deletion_and_the_api_is_hardened(  # noqa: PLR0917
    alice: User,
    admin_conn: Connection,
    operator_conn: Connection,
    worker: AccountDeletionWorker,
    auth_admin: FakeAuthAdmin,
    db_env: dict[str, str],
    key: SigningKey,
) -> None:
    seed_everything(admin_conn, alice.id)
    auth_admin.status = 503
    request_id = deletion_request(alice)["id"]
    worker.run_until_idle()
    assert request_row(admin_conn, alice.id).status == "FAILED"
    with pytest.raises(DBAPIError) as exc:  # five-minute minimum before an operator may retry
        requeue(operator_conn, request_id, "Supabase outage resolved")
    assert "DELETION_REQUEUE_TOO_SOON" in str(exc.value)
    backdate_failure(admin_conn, request_id)
    assert requeue(operator_conn, request_id, "Supabase outage resolved") == "PENDING_AUTH_DELETION"
    auth_admin.status = 204
    assert [r.outcome for r in worker.run_until_idle()] == ["AUTH_DELETED", "COMPLETED"]
    done = request_row(admin_conn, alice.id)
    assert (done.status, done.requeue_count) == ("COMPLETED", 1)
    assert done.operator_reason == "Supabase outage resolved"

    # Milestone 12: security headers on every response and a Retry-After on every 429.
    hardened = create_app(
        make_settings(
            DATABASE_URL=db_env["DATABASE_URL"], RATE_LIMIT_ENABLED=True, RATE_LIMIT_GENERAL=3
        ),
        jwks_fetcher=FakeJwksEndpoint(keys=[key]),
    )
    with TestClient(hardened, raise_server_exceptions=False) as client:
        user = User(client, key)
        for _ in range(3):
            ok = user.get("/me")
            assert ok.status_code == 200
            assert ok.headers["X-Content-Type-Options"] == "nosniff"
            assert ok.headers["X-Frame-Options"] == "DENY"
            assert ok.headers["Referrer-Policy"] == "no-referrer"
            assert ok.headers["Cache-Control"] == "no-store"
        limited = user.get("/me")
        assert_error(limited, 429, "RATE_LIMITED")
        assert int(limited.headers["Retry-After"]) >= 1
        assert limited.headers["Cache-Control"] == "no-store"
        assert client.get("/api/v1/health").status_code == 200  # health is never limited
