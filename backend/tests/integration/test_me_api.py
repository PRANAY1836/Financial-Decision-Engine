"""GET/PATCH /api/v1/me end to end: JWT -> fde_api_role pool -> SET LOCAL ROLE -> RLS."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Connection, create_engine, text

from app.db.session import create_session_factory
from app.main import create_app
from tests.conftest import make_settings
from tests.jwt_factory import (
    FakeJwksEndpoint,
    SigningKey,
    claims,
    ec_signing_key,
    mint,
    rsa_signing_key,
)

pytestmark = pytest.mark.usefixtures("clean_profiles")

DEFAULT_PROFILE = {
    "display_name": None,
    "timezone": "Asia/Kolkata",
    "currency_code": "INR",
    "safety_buffer_inr": "0.00",
    "default_horizon_days": 30,
    "default_income_certainty": "CONFIRMED_ONLY",
}


@pytest.fixture(scope="module")
def rsa_key() -> SigningKey:
    return rsa_signing_key("it-rsa")


@pytest.fixture(scope="module")
def ec_key() -> SigningKey:
    return ec_signing_key("it-ec")


@pytest.fixture
def app(db_env: dict[str, str], rsa_key: SigningKey, ec_key: SigningKey) -> FastAPI:
    settings = make_settings(DATABASE_URL=db_env["DATABASE_URL"])
    return create_app(settings, jwks_fetcher=FakeJwksEndpoint(keys=[rsa_key, ec_key]))


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


def auth(key: SigningKey, user_id: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {mint(key, claims(user_id))}"}


def profile_rows(admin_conn: Connection) -> dict[str, Any]:
    admin_conn.rollback()
    rows = admin_conn.execute(text("SELECT * FROM app.user_profiles")).mappings().all()
    return {str(r["user_id"]): dict(r) for r in rows}


@pytest.mark.parametrize("key_name", ["rsa_key", "ec_key"])
def test_get_me_auto_provisions_exactly_once(
    request: pytest.FixtureRequest, client: TestClient, admin_conn: Connection, key_name: str
) -> None:
    key: SigningKey = request.getfixturevalue(key_name)
    user_id = str(uuid.uuid4())

    first = client.get("/api/v1/me", headers=auth(key, user_id))
    second = client.get("/api/v1/me", headers=auth(key, user_id))

    assert first.status_code == 200, first.text
    assert second.status_code == 200
    body = first.json()
    assert body["user_id"] == user_id
    assert {k: body[k] for k in DEFAULT_PROFILE} == DEFAULT_PROFILE
    assert '"safety_buffer_inr":"0.00"' in first.text  # a string, never a JSON float
    assert second.json() == body  # idempotent: same row, same timestamps
    assert "deletion_requested_at" not in body
    assert list(profile_rows(admin_conn)) == [user_id]


def test_patch_persists_exact_decimal_strings(
    client: TestClient, admin_conn: Connection, rsa_key: SigningKey
) -> None:
    user_id = str(uuid.uuid4())
    created = client.get("/api/v1/me", headers=auth(rsa_key, user_id)).json()

    response = client.patch(
        "/api/v1/me",
        headers=auth(rsa_key, user_id),
        json={
            "display_name": "Asha",
            "timezone": "Asia/Tokyo",
            "safety_buffer_inr": "1234.5",
            "default_horizon_days": 90,
            "default_income_certainty": "INCLUDE_ESTIMATED",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["safety_buffer_inr"] == "1234.50"
    assert body["display_name"] == "Asha"
    assert body["timezone"] == "Asia/Tokyo"
    assert body["default_horizon_days"] == 90
    assert body["default_income_certainty"] == "INCLUDE_ESTIMATED"
    assert body["created_at"] == created["created_at"]
    assert body["updated_at"] > created["updated_at"]

    row = profile_rows(admin_conn)[user_id]
    assert row["safety_buffer_inr"] == Decimal("1234.50")
    assert row["updated_at"] > row["created_at"]

    largest = client.patch(
        "/api/v1/me", headers=auth(rsa_key, user_id), json={"safety_buffer_inr": "999999999999.99"}
    )
    assert largest.status_code == 200
    assert largest.json()["safety_buffer_inr"] == "999999999999.99"
    assert profile_rows(admin_conn)[user_id]["safety_buffer_inr"] == Decimal("999999999999.99")
    reread = client.get("/api/v1/me", headers=auth(rsa_key, user_id)).json()
    assert reread["safety_buffer_inr"] == "999999999999.99"
    assert reread["display_name"] == "Asha"  # untouched fields are kept


def test_patch_as_first_call_auto_provisions(
    client: TestClient, admin_conn: Connection, ec_key: SigningKey
) -> None:
    user_id = str(uuid.uuid4())
    response = client.patch(
        "/api/v1/me", headers=auth(ec_key, user_id), json={"default_horizon_days": 7}
    )
    assert response.status_code == 200, response.text
    assert response.json()["default_horizon_days"] == 7
    assert profile_rows(admin_conn)[user_id]["default_horizon_days"] == 7


@pytest.mark.parametrize(
    "body",
    [
        pytest.param({"user_id": "00000000-0000-0000-0000-000000000000"}, id="user_id"),
        pytest.param({"currency_code": "USD"}, id="currency_code"),
        pytest.param({"deletion_requested_at": None}, id="deletion_requested_at"),
        pytest.param({"safety_buffer_inr": "-1.00"}, id="negative-buffer"),
        pytest.param({"safety_buffer_inr": "1.005"}, id="three-decimals"),
        pytest.param({"safety_buffer_inr": 99.99}, id="json-float"),
        pytest.param({"timezone": "Not/AZone"}, id="bad-timezone"),
        pytest.param({"default_horizon_days": 0}, id="horizon-0"),
        pytest.param({"default_horizon_days": 366}, id="horizon-366"),
    ],
)
def test_patch_validation_errors_return_422_and_change_nothing(
    client: TestClient, admin_conn: Connection, rsa_key: SigningKey, body: dict[str, Any]
) -> None:
    user_id = str(uuid.uuid4())
    client.get("/api/v1/me", headers=auth(rsa_key, user_id))
    before = profile_rows(admin_conn)[user_id]

    response = client.patch("/api/v1/me", headers=auth(rsa_key, user_id), json=body)

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "VALIDATION_ERROR"
    assert profile_rows(admin_conn)[user_id] == before


def test_deletion_lockout_blocks_get_and_patch(
    client: TestClient, admin_conn: Connection, rsa_key: SigningKey
) -> None:
    user_id = str(uuid.uuid4())
    assert client.get("/api/v1/me", headers=auth(rsa_key, user_id)).status_code == 200

    # Test setup through the bootstrap superuser: FORCE RLS hides the row from
    # fde_migrator (see test_owner_migrator_is_subject_to_forced_rls).
    admin_conn.execute(
        text("UPDATE app.user_profiles SET deletion_requested_at = now() WHERE user_id = :uid"),
        {"uid": user_id},
    )
    admin_conn.commit()
    before = profile_rows(admin_conn)[user_id]

    get_response = client.get(
        "/api/v1/me", headers={**auth(rsa_key, user_id), "X-Request-ID": "lockout-get-01"}
    )
    patch_response = client.patch(
        "/api/v1/me",
        headers={**auth(rsa_key, user_id), "X-Request-ID": "lockout-patch-01"},
        json={"display_name": "still here"},
    )

    for response, request_id in (
        (get_response, "lockout-get-01"),
        (patch_response, "lockout-patch-01"),
    ):
        assert response.status_code == 403
        assert response.json() == {
            "error": {
                "code": "ACCOUNT_DELETION_IN_PROGRESS",
                "message": "Account deletion is in progress; this account can no longer be used.",
                "details": None,
                "request_id": request_id,
            }
        }
    assert profile_rows(admin_conn)[user_id] == before


def test_pooled_connection_never_leaks_role_or_user_between_requests(
    app: FastAPI, db_env: dict[str, str], rsa_key: SigningKey, ec_key: SigningKey
) -> None:
    # Exactly one pooled connection, so every request reuses the same backend.
    engine = create_engine(
        app.state.settings.sqlalchemy_url, pool_size=1, max_overflow=0, pool_pre_ping=True
    )
    app.state.engine.dispose()
    app.state.engine = engine
    app.state.session_factory = create_session_factory(engine)
    user_a, user_b = str(uuid.uuid4()), str(uuid.uuid4())

    def pooled_state() -> tuple[int, str, str | None, str]:
        with engine.connect() as conn:
            row = conn.execute(
                text(
                    "SELECT pg_backend_pid() AS pid, current_user AS role, "
                    "current_setting('app.current_user_id', true) AS uid, "
                    "has_schema_privilege('app', 'USAGE')::text AS can_use_app"
                )
            ).one()
            conn.rollback()
            return row.pid, row.role, row.uid, row.can_use_app

    states = []
    with TestClient(app, raise_server_exceptions=False) as client:
        steps: list[tuple[str, str, SigningKey, dict[str, Any] | None, int]] = [
            ("GET", user_a, rsa_key, None, 200),
            ("GET", user_b, ec_key, None, 200),
            ("PATCH", user_a, rsa_key, {"display_name": "A only"}, 200),
            ("PATCH", user_a, rsa_key, {"user_id": user_b}, 422),  # rolled back
            ("GET", user_b, ec_key, None, 200),
        ]
        bodies = []
        for method, user, key, body, expected in steps:
            response = client.request(method, "/api/v1/me", headers=auth(key, user), json=body)
            assert response.status_code == expected, response.text
            bodies.append(response.json())
            states.append(pooled_state())

    assert bodies[0]["user_id"] == user_a
    assert bodies[1]["user_id"] == user_b
    assert bodies[2]["display_name"] == "A only"
    assert bodies[4]["user_id"] == user_b
    assert bodies[4]["display_name"] is None  # B never sees A's write

    assert len({pid for pid, _, _, _ in states}) == 1  # same physical connection
    for _, role, uid, can_use_app in states:
        assert role == "fde_api_role"  # SET LOCAL ROLE ended with the transaction
        assert uid in (None, "")  # set_config(..., true) ended with it too
        assert can_use_app == "false"  # NOINHERIT: no fde_rls_user privileges left
    engine.dispose()
