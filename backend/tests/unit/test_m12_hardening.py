"""Rate limiting and security headers (Milestone 12), no database needed."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from app.core.rate_limit import (
    RateLimitPolicy,
    SlidingWindowRateLimiter,
    classify,
)
from app.main import create_app
from tests.conftest import make_settings
from tests.integration.helpers import bearer
from tests.jwt_factory import FakeJwksEndpoint, SigningKey, rsa_signing_key

PREFIX = "/api/v1"


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture(scope="module")
def key() -> SigningKey:
    return rsa_signing_key("unit-m12")


def limited_client(key: SigningKey, **overrides: object) -> TestClient:
    settings = make_settings(RATE_LIMIT_ENABLED=True, **overrides)
    return TestClient(
        create_app(settings, jwks_fetcher=FakeJwksEndpoint(keys=[key])),
        raise_server_exceptions=False,
    )


def test_window_slides_and_retry_after_is_exact() -> None:
    clock = FakeClock()
    limiter = SlidingWindowRateLimiter(
        {
            "general": RateLimitPolicy(2, 60),
            "write_heavy": RateLimitPolicy(1, 60),
            "deletion": RateLimitPolicy(1, 60),
        },
        clock=clock,
    )
    assert limiter.check("general", "a").allowed
    clock.now += 10
    assert limiter.check("general", "a").allowed
    refused = limiter.check("general", "a")
    assert not refused.allowed
    assert refused.retry_after_seconds == 50
    assert limiter.check("general", "b").allowed  # another key
    assert limiter.check("write_heavy", "a").allowed  # another tier
    clock.now += 50  # the first hit leaves the window
    assert limiter.check("general", "a").allowed
    assert not limiter.check("general", "a").allowed
    limiter.reset()
    assert limiter.check("general", "a").allowed


def test_retry_after_is_at_least_one_second() -> None:
    clock = FakeClock()
    limiter = SlidingWindowRateLimiter(
        {
            "general": RateLimitPolicy(1, 1),
            "write_heavy": RateLimitPolicy(1, 1),
            "deletion": RateLimitPolicy(1, 1),
        },
        clock=clock,
    )
    assert limiter.check("general", "k").allowed
    clock.now += 0.999
    assert limiter.check("general", "k").retry_after_seconds == 1


def test_old_keys_are_evicted_beyond_the_cap() -> None:
    limiter = SlidingWindowRateLimiter(
        {
            "general": RateLimitPolicy(1, 60),
            "write_heavy": RateLimitPolicy(1, 60),
            "deletion": RateLimitPolicy(1, 60),
        },
        max_keys=2,
    )
    for name in ("a", "b", "c"):
        assert limiter.check("general", name).allowed
    assert limiter.check("general", "a").allowed  # "a" was evicted, so it starts fresh


@pytest.mark.parametrize(
    ("method", "path", "tier"),
    [
        ("GET", f"{PREFIX}/accounts", "general"),
        ("POST", f"{PREFIX}/transactions", "general"),
        ("POST", f"{PREFIX}/me/deletion", "deletion"),
        ("POST", f"{PREFIX}/me/deletion/", "deletion"),
        ("GET", f"{PREFIX}/me/deletion", "general"),
        ("POST", f"{PREFIX}/imports/csv/preview", "write_heavy"),
        ("POST", f"{PREFIX}/imports/csv/{uuid.uuid4()}/commit", "write_heavy"),
        ("POST", f"{PREFIX}/simulator/evaluate", "write_heavy"),
        ("POST", f"{PREFIX}/simulator/scenarios", "write_heavy"),
        ("POST", f"{PREFIX}/simulator/scenarios/{uuid.uuid4()}/evaluate", "write_heavy"),
        ("POST", f"{PREFIX}/simulator/scenarios/{uuid.uuid4()}/archive", "general"),
        ("GET", f"{PREFIX}/health", None),
        ("OPTIONS", f"{PREFIX}/accounts", None),
        ("GET", "/elsewhere", None),
    ],
)
def test_classification(method: str, path: str, tier: str | None) -> None:
    assert classify(method, path, PREFIX) == tier


def test_429_uses_the_error_envelope_and_retry_after(key: SigningKey) -> None:
    with limited_client(key, RATE_LIMIT_GENERAL=2) as client:
        for _ in range(2):
            assert client.get(f"{PREFIX}/me").status_code == 401
        response = client.get(f"{PREFIX}/me", headers={"X-Request-ID": "req-12345678"})
    assert response.status_code == 429
    assert int(response.headers["Retry-After"]) >= 1
    error = response.json()["error"]
    assert error["code"] == "RATE_LIMITED"
    assert error["request_id"] == "req-12345678"
    assert response.headers["X-Request-ID"] == "req-12345678"
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Content-Type-Options"] == "nosniff"


def test_users_have_their_own_budget_and_health_is_unlimited(key: SigningKey) -> None:
    alice, bob = str(uuid.uuid4()), str(uuid.uuid4())
    with limited_client(key, RATE_LIMIT_GENERAL=2) as client:
        for _ in range(2):
            client.get(f"{PREFIX}/me", headers=bearer(key, alice))
        assert client.get(f"{PREFIX}/me", headers=bearer(key, alice)).status_code == 429
        assert client.get(f"{PREFIX}/me", headers=bearer(key, bob)).status_code != 429
        for _ in range(5):
            assert client.get(f"{PREFIX}/health").status_code != 429


def test_a_forged_token_falls_back_to_the_address(key: SigningKey) -> None:
    other = rsa_signing_key("unit-m12-other")
    victim = str(uuid.uuid4())
    with limited_client(key, RATE_LIMIT_GENERAL=2) as client:
        for _ in range(2):
            assert client.get(f"{PREFIX}/me", headers=bearer(other, victim)).status_code == 401
        # The forged sub never consumed the victim's budget; the address did.
        assert client.get(f"{PREFIX}/me", headers=bearer(other, victim)).status_code == 429
        assert client.get(f"{PREFIX}/me", headers=bearer(key, victim)).status_code != 429


def test_deletion_has_its_own_stricter_tier(key: SigningKey) -> None:
    user = str(uuid.uuid4())
    with limited_client(key, RATE_LIMIT_DELETION=1) as client:
        first = client.post(f"{PREFIX}/me/deletion", headers=bearer(key, user), json={})
        assert first.status_code != 429
        second = client.post(f"{PREFIX}/me/deletion", headers=bearer(key, user), json={})
        assert second.status_code == 429
        assert client.get(f"{PREFIX}/me", headers=bearer(key, user)).status_code != 429


def test_the_limiter_can_be_reset_and_is_off_by_default(key: SigningKey) -> None:
    with limited_client(key, RATE_LIMIT_GENERAL=1) as client:
        assert client.get(f"{PREFIX}/me").status_code == 401
        assert client.get(f"{PREFIX}/me").status_code == 429
        client.app.state.rate_limiter.reset()  # type: ignore[attr-defined]
        assert client.get(f"{PREFIX}/me").status_code == 401
    with TestClient(create_app(make_settings()), raise_server_exceptions=False) as plain:
        assert plain.app.state.rate_limiter is None  # type: ignore[attr-defined]
        assert all(plain.get(f"{PREFIX}/me").status_code == 401 for _ in range(30))


def test_security_headers_on_every_response(unit_client: TestClient) -> None:
    for response in (
        unit_client.get(f"{PREFIX}/health"),
        unit_client.get(f"{PREFIX}/me"),  # 401
        unit_client.get(f"{PREFIX}/does-not-exist"),  # 404
        unit_client.options(
            f"{PREFIX}/accounts",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "GET",
            },
        ),
        unit_client.get("/nowhere"),
    ):
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        assert response.headers["X-Frame-Options"] == "DENY"
        assert response.headers["Referrer-Policy"] == "no-referrer"
    assert unit_client.get(f"{PREFIX}/health").headers["Cache-Control"] == "no-store"
    assert unit_client.get(f"{PREFIX}/me").headers["Cache-Control"] == "no-store"
    assert "Cache-Control" not in unit_client.get("/nowhere").headers


def test_settings_reject_nonsense_limits() -> None:
    for name in ("RATE_LIMIT_GENERAL", "RATE_LIMIT_WRITE_HEAVY", "RATE_LIMIT_DELETION"):
        with pytest.raises(ValueError, match=name):
            make_settings(**{name: 0})
