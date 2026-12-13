"""Categories end to end, plus the deletion lockout on every Milestone 3 route."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Connection, text

from app.main import create_app
from app.services.categories import STARTER_CATEGORIES
from tests.conftest import make_settings
from tests.integration.helpers import bearer
from tests.jwt_factory import FakeJwksEndpoint, SigningKey, ec_signing_key

pytestmark = pytest.mark.usefixtures("clean_profiles")

EXPECTED_EXPENSE = [
    "Dining & Food Delivery",
    "Education",
    "Groceries",
    "Healthcare",
    "Miscellaneous",
    "Rent & Housing",
    "Shopping",
    "Subscriptions",
    "Transport & Fuel",
    "Utilities & Bills",
]
EXPECTED_INCOME = ["Freelance / Side Income", "Interest & Refunds", "Other Income", "Salary"]


@pytest.fixture(scope="module")
def key() -> SigningKey:
    return ec_signing_key("it-m3-categories")


@pytest.fixture
def app(db_env: dict[str, str], key: SigningKey) -> FastAPI:
    settings = make_settings(DATABASE_URL=db_env["DATABASE_URL"])
    return create_app(settings, jwks_fetcher=FakeJwksEndpoint(keys=[key]))


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


def names(response: Any, kind: str | None = None) -> list[str]:
    assert response.status_code == 200, response.text
    return [c["name"] for c in response.json() if kind is None or c["kind"] == kind]


def category_count(admin_conn: Connection, user_id: str) -> int:
    admin_conn.rollback()
    count = admin_conn.execute(
        text("SELECT count(*) FROM app.categories WHERE user_id = :u"), {"u": user_id}
    ).scalar_one()
    assert isinstance(count, int)
    return count


def test_first_get_seeds_starter_categories_once(
    client: TestClient, key: SigningKey, admin_conn: Connection
) -> None:
    user = str(uuid.uuid4())
    headers = bearer(key, user)
    first = client.get("/api/v1/categories", headers=headers)
    assert names(first, "EXPENSE") == EXPECTED_EXPENSE
    assert names(first, "INCOME") == EXPECTED_INCOME
    assert all(c["is_system"] and not c["is_archived"] for c in first.json())
    assert len(STARTER_CATEGORIES) == 14

    second = client.get("/api/v1/categories", headers=headers)
    assert second.json() == first.json()
    assert category_count(admin_conn, user) == 14

    assert names(client.get("/api/v1/categories?kind=INCOME", headers=headers)) == EXPECTED_INCOME
    assert names(client.get("/api/v1/categories?kind=EXPENSE", headers=headers)) == EXPECTED_EXPENSE
    bad = client.get("/api/v1/categories?kind=TRANSFER", headers=headers)
    assert bad.status_code == 422


def test_concurrent_first_requests_seed_exactly_once(
    app: FastAPI, key: SigningKey, admin_conn: Connection
) -> None:
    user = str(uuid.uuid4())
    headers = bearer(key, user)
    # One client (one app lifespan, one engine); requests run concurrently in threads.
    with TestClient(app, raise_server_exceptions=False) as client:
        assert client.get("/api/v1/me", headers=headers).status_code == 200  # provision

        def fetch(_: int) -> int:
            return client.get("/api/v1/categories", headers=headers).status_code

        with ThreadPoolExecutor(max_workers=6) as pool:
            statuses = list(pool.map(fetch, range(6)))
    assert statuses == [200] * 6
    assert category_count(admin_conn, user) == 14


def test_custom_category_create_conflict_archive_and_unarchive(
    client: TestClient, key: SigningKey
) -> None:
    headers = bearer(key, str(uuid.uuid4()))
    created = client.post(
        "/api/v1/categories", headers=headers, json={"name": " Pets ", "kind": "EXPENSE"}
    )
    assert created.status_code == 201, created.text
    pets = created.json()
    assert (pets["name"], pets["kind"], pets["is_system"]) == ("Pets", "EXPENSE", False)

    duplicate = client.post(
        "/api/v1/categories", headers=headers, json={"name": "PETS", "kind": "EXPENSE"}
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "CATEGORY_NAME_CONFLICT"
    # Same name, other kind: allowed.
    income = client.post(
        "/api/v1/categories", headers=headers, json={"name": "Pets", "kind": "INCOME"}
    )
    assert income.status_code == 201

    # Starter names conflict too (once seeded).
    client.get("/api/v1/categories", headers=headers)
    clash = client.post(
        "/api/v1/categories", headers=headers, json={"name": "groceries", "kind": "EXPENSE"}
    )
    assert clash.json()["error"]["code"] == "CATEGORY_NAME_CONFLICT"

    archived = client.patch(
        f"/api/v1/categories/{pets['id']}", headers=headers, json={"is_archived": True}
    )
    assert archived.status_code == 200
    assert archived.json()["is_archived"] is True
    assert "Pets" not in names(client.get("/api/v1/categories?kind=EXPENSE", headers=headers))
    assert "Pets" in names(
        client.get("/api/v1/categories?kind=EXPENSE&include_archived=true", headers=headers)
    )

    replacement = client.post(
        "/api/v1/categories", headers=headers, json={"name": "pets", "kind": "EXPENSE"}
    )
    assert replacement.status_code == 201
    unarchive = client.patch(
        f"/api/v1/categories/{pets['id']}", headers=headers, json={"is_archived": False}
    )
    assert unarchive.status_code == 409
    assert unarchive.json()["error"]["code"] == "CATEGORY_NAME_CONFLICT"
    renamed = client.patch(
        f"/api/v1/categories/{pets['id']}",
        headers=headers,
        json={"name": "Pets (old)", "is_archived": False},
    )
    assert renamed.status_code == 200, renamed.text
    assert (renamed.json()["name"], renamed.json()["is_archived"]) == ("Pets (old)", False)

    for body in ({}, {"kind": "INCOME"}, {"is_system": True}, {"is_archived": "yes"}):
        response = client.patch(f"/api/v1/categories/{pets['id']}", headers=headers, json=body)
        assert response.status_code == 422, body


def test_archived_starter_is_not_reseeded_and_custom_first_still_seeds(
    client: TestClient, key: SigningKey, admin_conn: Connection
) -> None:
    user = str(uuid.uuid4())
    headers = bearer(key, user)
    # A custom category created before the first list does not suppress the starter set,
    # and a same-named custom category is kept instead of a duplicate system one.
    client.post("/api/v1/categories", headers=headers, json={"name": "Salary", "kind": "INCOME"})
    listed = client.get("/api/v1/categories?kind=INCOME", headers=headers).json()
    salary = [c for c in listed if c["name"].lower() == "salary"]
    assert len(salary) == 1
    assert salary[0]["is_system"] is False
    assert category_count(admin_conn, user) == 14

    groceries = next(
        c
        for c in client.get("/api/v1/categories", headers=headers).json()
        if c["name"] == "Groceries"
    )
    client.patch(
        f"/api/v1/categories/{groceries['id']}", headers=headers, json={"is_archived": True}
    )
    assert "Groceries" not in names(client.get("/api/v1/categories", headers=headers))
    assert category_count(admin_conn, user) == 14


def test_other_users_categories_are_invisible_and_404(client: TestClient, key: SigningKey) -> None:
    alice, bob = bearer(key, str(uuid.uuid4())), bearer(key, str(uuid.uuid4()))
    pets = client.post(
        "/api/v1/categories", headers=alice, json={"name": "Pets", "kind": "EXPENSE"}
    ).json()
    bob_ids = {
        c["id"] for c in client.get("/api/v1/categories?include_archived=true", headers=bob).json()
    }
    assert pets["id"] not in bob_ids
    for body in ({"name": "mine"}, {"is_archived": True}):
        response = client.patch(f"/api/v1/categories/{pets['id']}", headers=bob, json=body)
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "NOT_FOUND"
    for bad in (str(uuid.uuid4()), "nope"):
        response = client.patch(f"/api/v1/categories/{bad}", headers=alice, json={"name": "x"})
        assert response.status_code == 404
    alice_view = client.get("/api/v1/categories?kind=EXPENSE", headers=alice).json()
    assert any(c["id"] == pets["id"] and c["name"] == "Pets" for c in alice_view)


def test_deletion_lockout_blocks_every_milestone_3_route(
    client: TestClient, key: SigningKey, admin_conn: Connection
) -> None:
    user = str(uuid.uuid4())
    headers = bearer(key, user)
    account = client.post(
        "/api/v1/accounts", headers=headers, json={"name": "Cash", "account_type": "CASH"}
    ).json()
    category = client.post(
        "/api/v1/categories", headers=headers, json={"name": "Pets", "kind": "EXPENSE"}
    ).json()

    admin_conn.rollback()
    admin_conn.execute(
        text("UPDATE app.user_profiles SET deletion_requested_at = now() WHERE user_id = :u"),
        {"u": user},
    )
    admin_conn.commit()

    snapshot = {"balance_inr": "1.00", "boundary_mode": "END_OF_DAY", "snapshot_date": "2026-01-01"}
    calls = [
        ("GET", "/api/v1/accounts", None),
        ("POST", "/api/v1/accounts", {"name": "Bank", "account_type": "BANK_SAVINGS"}),
        ("GET", f"/api/v1/accounts/{account['id']}", None),
        ("PATCH", f"/api/v1/accounts/{account['id']}", {"name": "x"}),
        ("POST", f"/api/v1/accounts/{account['id']}/snapshots", snapshot),
        ("GET", f"/api/v1/accounts/{account['id']}/snapshots", None),
        ("GET", "/api/v1/categories", None),
        ("POST", "/api/v1/categories", {"name": "Gifts", "kind": "EXPENSE"}),
        ("PATCH", f"/api/v1/categories/{category['id']}", {"is_archived": True}),
    ]
    for method, path, body in calls:
        response = client.request(method, path, headers=headers, json=body)
        assert response.status_code == 403, (method, path, response.text)
        assert response.json()["error"]["code"] == "ACCOUNT_DELETION_IN_PROGRESS"

    admin_conn.rollback()
    counts = admin_conn.execute(
        text(
            "SELECT (SELECT count(*) FROM app.accounts WHERE user_id = :u), "
            "(SELECT count(*) FROM app.categories WHERE user_id = :u), "
            "(SELECT count(*) FROM app.balance_snapshots WHERE user_id = :u), "
            "(SELECT name FROM app.accounts WHERE user_id = :u)"
        ),
        {"u": user},
    ).one()
    assert tuple(counts) == (1, 1, 0, "Cash")  # nothing changed, nothing seeded


def test_unauthenticated_requests_get_401(client: TestClient) -> None:
    for method, path in (
        ("GET", "/api/v1/accounts"),
        ("POST", "/api/v1/accounts"),
        ("GET", "/api/v1/categories"),
        ("GET", f"/api/v1/accounts/{uuid.uuid4()}/snapshots"),
    ):
        response = client.request(method, path)
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "UNAUTHORIZED"
