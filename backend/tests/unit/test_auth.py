"""Local JWT verification against a cached JWKS (no database, no network)."""

from __future__ import annotations

import json
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
from cryptography.hazmat.primitives import serialization
from fastapi.testclient import TestClient

from app.core.auth import (
    JWKSCache,
    JWKSUnavailableError,
    TokenRejectedError,
    TokenVerifier,
    extract_bearer_token,
    fetch_jwks,
    parse_jwks,
)
from app.main import create_app
from tests.conftest import make_settings
from tests.jwt_factory import (
    TEST_AUDIENCE,
    TEST_ISSUER,
    FakeJwksEndpoint,
    SigningKey,
    claims,
    ec_signing_key,
    hs256_token,
    jwks_document,
    mint,
    rsa_signing_key,
    tamper_payload,
    unsigned_token,
)


@pytest.fixture(scope="module")
def rsa_key() -> SigningKey:
    return rsa_signing_key("rsa-key-1")


@pytest.fixture(scope="module")
def ec_key() -> SigningKey:
    return ec_signing_key("ec-key-1")


@pytest.fixture
def endpoint(rsa_key: SigningKey, ec_key: SigningKey) -> FakeJwksEndpoint:
    return FakeJwksEndpoint(keys=[rsa_key, ec_key])


class FakeClock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


def make_verifier(
    fetcher: Callable[[str], Any], *, clock: Callable[[], float] | None = None, ttl: float = 600
) -> TokenVerifier:
    cache = JWKSCache(
        "https://fde-test.supabase.invalid/auth/v1/.well-known/jwks.json",
        ttl,
        fetcher=fetcher,
        clock=clock or time.monotonic,
    )
    return TokenVerifier(jwks=cache, issuer=TEST_ISSUER, audience=TEST_AUDIENCE)


# --- Valid tokens -------------------------------------------------------------


@pytest.mark.parametrize("key_name", ["rsa_key", "ec_key"])
def test_valid_rs256_and_es256_tokens_are_accepted(
    request: pytest.FixtureRequest, endpoint: FakeJwksEndpoint, key_name: str
) -> None:
    key: SigningKey = request.getfixturevalue(key_name)
    subject = str(uuid.uuid4())
    user = make_verifier(endpoint).verify(mint(key, claims(subject)))
    assert user.user_id == uuid.UUID(subject)
    assert key.alg in {"RS256", "ES256"}


# --- Rejected tokens: through the real API (401 envelope, no leakage) ---------

TokenBuilder = Callable[[SigningKey, SigningKey], str | None]


def _public_pem(key: SigningKey) -> bytes:
    return key.private_key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )


REJECTED_TOKENS: dict[str, TokenBuilder] = {
    "missing-header": lambda r, e: None,
    "malformed-not-a-jwt": lambda r, e: "not-a-jwt",
    "malformed-three-garbage-segments": lambda r, e: "abc.def.ghi",
    "expired": lambda r, e: mint(r, claims(lifetime_seconds=-120)),
    "not-yet-valid": lambda r, e: mint(r, claims(nbf=9_999_999_999)),
    "tampered-signature": lambda r, e: tamper_payload(mint(r, claims()), sub=str(uuid.uuid4())),
    "tampered-signature-es256": lambda r, e: tamper_payload(mint(e, claims()), role="service_role"),
    "alg-none": lambda r, e: unsigned_token(claims(), kid=r.kid),
    "hs256-random-secret": lambda r, e: hs256_token(claims(), r.kid, b"0" * 32),
    "hs256-public-key-confusion": lambda r, e: hs256_token(claims(), r.kid, _public_pem(r)),
    "wrong-issuer": lambda r, e: mint(r, claims(iss="https://evil.example.com/auth/v1")),
    "wrong-audience": lambda r, e: mint(r, claims(aud="anon")),
    "non-uuid-sub": lambda r, e: mint(r, claims("user-123")),
    "non-canonical-uuid-sub": lambda r, e: mint(r, claims(uuid.uuid4().hex)),
    "missing-sub": lambda r, e: mint(r, {k: v for k, v in claims().items() if k != "sub"}),
    "missing-exp": lambda r, e: mint(r, {k: v for k, v in claims().items() if k != "exp"}),
    "unknown-kid": lambda r, e: mint(rsa_signing_key("rogue"), claims()),
    "kid-points-at-other-algorithm": lambda r, e: mint(r, claims(), kid=e.kid),
    "signed-by-other-key-same-kid": lambda r, e: mint(rsa_signing_key(r.kid), claims()),
}


@pytest.mark.parametrize("case", list(REJECTED_TOKENS))
@pytest.mark.parametrize("method", ["GET", "PATCH"])
def test_invalid_tokens_get_401_envelope_without_leaking_the_token(  # noqa: PLR0917
    case: str,
    method: str,
    rsa_key: SigningKey,
    ec_key: SigningKey,
    endpoint: FakeJwksEndpoint,
    capsys: pytest.CaptureFixture[str],
) -> None:
    token = REJECTED_TOKENS[case](rsa_key, ec_key)
    headers = {"X-Request-ID": "auth-test-0001"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"

    app = create_app(make_settings(), jwks_fetcher=endpoint)
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.request(method, "/api/v1/me", headers=headers, json={"timezone": "UTC"})

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.json() == {
        "error": {
            "code": "UNAUTHORIZED",
            "message": "Authentication required.",
            "details": None,
            "request_id": "auth-test-0001",
        }
    }
    logs = capsys.readouterr().out
    assert "authentication rejected" in logs
    if token is not None:
        for fragment in {token, *(part for part in token.split(".") if len(part) > 8)}:
            assert fragment not in response.text
            assert fragment not in logs


@pytest.mark.parametrize(
    "authorization",
    ["Basic dXNlcjpwYXNz", "Bearer", "Bearer ", "Bearer a b", "Token abc.def.ghi", "bearer"],
)
def test_malformed_authorization_headers_get_401(
    authorization: str, endpoint: FakeJwksEndpoint
) -> None:
    with TestClient(create_app(make_settings(), jwks_fetcher=endpoint)) as client:
        response = client.get("/api/v1/me", headers={"Authorization": authorization})
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHORIZED"
    assert endpoint.calls == []  # rejected before any key lookup


def test_oversized_token_is_rejected_without_parsing() -> None:
    with pytest.raises(TokenRejectedError) as excinfo:
        extract_bearer_token("Bearer " + "a" * 9000)
    assert excinfo.value.reason == "token_too_long"


def test_scheme_is_case_insensitive() -> None:
    assert extract_bearer_token("bearer abc.def.ghi") == "abc.def.ghi"


def test_jwks_outage_without_cached_keys_returns_503(rsa_key: SigningKey) -> None:
    endpoint = FakeJwksEndpoint(keys=[rsa_key], fail=True)
    with TestClient(create_app(make_settings(), jwks_fetcher=endpoint)) as client:
        response = client.get(
            "/api/v1/me", headers={"Authorization": f"Bearer {mint(rsa_key, claims())}"}
        )
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "AUTH_UNAVAILABLE"


def test_health_stays_unauthenticated(endpoint: FakeJwksEndpoint) -> None:
    with TestClient(
        create_app(make_settings(), jwks_fetcher=endpoint), raise_server_exceptions=False
    ) as client:
        response = client.get("/api/v1/health")
    # Unit settings point at a closed port: 503, never 401.
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "DATABASE_UNAVAILABLE"
    assert endpoint.calls == []


# --- JWKS cache ----------------------------------------------------------------


def test_jwks_cache_hit_fetches_once(rsa_key: SigningKey, endpoint: FakeJwksEndpoint) -> None:
    verifier = make_verifier(endpoint)
    for _ in range(5):
        verifier.verify(mint(rsa_key, claims()))
    assert len(endpoint.calls) == 1


def test_jwks_cache_expires_after_ttl(rsa_key: SigningKey, endpoint: FakeJwksEndpoint) -> None:
    clock = FakeClock()
    verifier = make_verifier(endpoint, clock=clock, ttl=600)
    verifier.verify(mint(rsa_key, claims()))
    clock.now += 599
    verifier.verify(mint(rsa_key, claims()))
    assert len(endpoint.calls) == 1
    clock.now += 2
    verifier.verify(mint(rsa_key, claims()))
    assert len(endpoint.calls) == 2


def test_unknown_kid_forces_one_refresh_and_picks_up_rotated_key(rsa_key: SigningKey) -> None:
    endpoint = FakeJwksEndpoint(keys=[rsa_key])
    verifier = make_verifier(endpoint)
    verifier.verify(mint(rsa_key, claims()))
    assert len(endpoint.calls) == 1

    rotated = ec_signing_key("ec-rotated")
    endpoint.keys = [rsa_key, rotated]
    subject = str(uuid.uuid4())
    assert verifier.verify(mint(rotated, claims(subject))).user_id == uuid.UUID(subject)
    assert len(endpoint.calls) == 2  # exactly one forced refresh


def test_forced_refresh_is_rate_limited(rsa_key: SigningKey) -> None:
    clock = FakeClock()
    endpoint = FakeJwksEndpoint(keys=[rsa_key])
    verifier = make_verifier(endpoint, clock=clock)
    verifier.verify(mint(rsa_key, claims()))

    rogue = rsa_signing_key("rogue")
    for _ in range(20):
        with pytest.raises(TokenRejectedError) as excinfo:
            verifier.verify(mint(rogue, claims()))
        assert excinfo.value.reason == "unknown_kid"
    # Initial fetch + ONE forced refresh; the other 19 misses are rate-limited.
    assert len(endpoint.calls) == 2

    clock.now += 31
    with pytest.raises(TokenRejectedError):
        verifier.verify(mint(rogue, claims()))
    assert len(endpoint.calls) == 3  # one more forced refresh after the 30 s window


def test_concurrent_unknown_kid_misses_coalesce_into_one_refresh(rsa_key: SigningKey) -> None:
    endpoint = FakeJwksEndpoint(keys=[rsa_key])
    verifier = make_verifier(endpoint)
    verifier.verify(mint(rsa_key, claims()))
    rotated = rsa_signing_key("rsa-rotated")
    endpoint.keys = [rsa_key, rotated]
    endpoint.delay_seconds = 0.05
    token = mint(rotated, claims())

    errors: list[BaseException] = []

    def worker() -> None:
        try:
            verifier.verify(token)
        except BaseException as exc:  # pragma: no cover - surfaced below
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(16)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    assert len(endpoint.calls) == 2  # initial fetch + a single forced refresh


def test_refresh_failure_keeps_serving_cached_keys(rsa_key: SigningKey) -> None:
    clock = FakeClock()
    endpoint = FakeJwksEndpoint(keys=[rsa_key])
    verifier = make_verifier(endpoint, clock=clock, ttl=60)
    verifier.verify(mint(rsa_key, claims()))
    endpoint.fail = True
    clock.now += 61
    verifier.verify(mint(rsa_key, claims()))  # stale keys still verify
    assert len(endpoint.calls) == 2


def test_no_keys_at_all_raises_unavailable_and_backs_off(rsa_key: SigningKey) -> None:
    clock = FakeClock()
    endpoint = FakeJwksEndpoint(keys=[rsa_key], fail=True)
    verifier = make_verifier(endpoint, clock=clock)
    for _ in range(10):
        with pytest.raises(JWKSUnavailableError):
            verifier.verify(mint(rsa_key, claims()))
    assert len(endpoint.calls) == 1  # no fetch storm during an outage

    endpoint.fail = False
    clock.now += 31
    verifier.verify(mint(rsa_key, claims()))
    assert len(endpoint.calls) == 2


def test_parse_jwks_ignores_symmetric_and_non_signing_keys(
    rsa_key: SigningKey, ec_key: SigningKey
) -> None:
    document = jwks_document(rsa_key, ec_key)
    document["keys"] += [
        {"kty": "oct", "kid": "hmac", "k": "c2VjcmV0", "alg": "HS256"},
        {**rsa_key.public_jwk, "kid": "enc-key", "use": "enc"},
        {**rsa_key.public_jwk, "kid": "rs512", "alg": "RS512"},
        {**rsa_key.public_jwk, "kid": ""},
        "not-a-key",
    ]
    assert set(parse_jwks(document)) == {rsa_key.kid, ec_key.kid}
    with pytest.raises(JWKSUnavailableError):
        parse_jwks({"no": "keys"})


# --- Real HTTP fetch against a loopback JWKS endpoint --------------------------


@pytest.fixture
def jwks_http_server(rsa_key: SigningKey) -> Iterator[tuple[str, list[str]]]:
    body = json.dumps(jwks_document(rsa_key)).encode()
    paths: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            paths.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", paths
    finally:
        server.shutdown()
        server.server_close()


def test_fetches_the_exact_supabase_jwks_path_over_http(
    jwks_http_server: tuple[str, list[str]], rsa_key: SigningKey
) -> None:
    base_url, paths = jwks_http_server
    settings = make_settings(SUPABASE_URL=base_url)
    verifier = TokenVerifier(
        jwks=JWKSCache(settings.jwks_url, settings.jwks_cache_ttl_seconds, fetcher=fetch_jwks),
        issuer=settings.jwt_issuer,
        audience=settings.supabase_jwt_audience,
    )
    subject = str(uuid.uuid4())
    token = mint(rsa_key, claims(subject, iss=f"{base_url}/auth/v1"))
    assert verifier.verify(token).user_id == uuid.UUID(subject)
    assert paths == ["/auth/v1/.well-known/jwks.json"]
