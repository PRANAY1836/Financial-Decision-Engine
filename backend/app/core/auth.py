"""Local verification of Supabase Auth JWTs against a cached JWKS (ADR-0007).

* Only asymmetric ``RS256`` and ``ES256`` are accepted. ``none``, every HMAC
  algorithm and anything else is rejected before a key is even looked up.
* Signing keys come from the project's JWKS
  (``{SUPABASE_URL}/auth/v1/.well-known/jwks.json``), cached for
  ``JWKS_CACHE_TTL_SECONDS``. An unknown ``kid`` triggers at most one forced
  refresh, serialised by a lock (concurrent misses coalesce into a single
  fetch) and rate-limited by ``FORCED_REFRESH_MIN_INTERVAL_SECONDS``.
* ``exp``, ``iss``, ``aud`` and a UUID ``sub`` are required.
* Raw tokens are never logged or echoed: failures carry only a short reason code.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import jwt
from jwt import PyJWK

logger = logging.getLogger("app.auth")

ALLOWED_ALGORITHMS: frozenset[str] = frozenset({"RS256", "ES256"})
JWKS_FETCH_TIMEOUT_SECONDS = 5
JWKS_MAX_BYTES = 256 * 1024
FORCED_REFRESH_MIN_INTERVAL_SECONDS = 30.0
MAX_TOKEN_LENGTH = 8192

JwksFetcher = Callable[[str], Mapping[str, Any]]


class TokenRejectedError(Exception):
    """The bearer token is missing or invalid. ``reason`` is safe to log."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class JWKSUnavailableError(Exception):
    """No signing keys could be obtained from the JWKS endpoint."""


@dataclass(frozen=True, slots=True)
class AuthenticatedUser:
    user_id: UUID


def fetch_jwks(url: str) -> Mapping[str, Any]:
    """Download a JWKS document (HTTPS enforced by Settings; size-capped)."""
    request = urllib.request.Request(  # noqa: S310  # scheme validated in Settings
        url, headers={"Accept": "application/json", "User-Agent": "fde-api/jwks"}
    )
    with urllib.request.urlopen(  # noqa: S310  # scheme validated in Settings
        request, timeout=JWKS_FETCH_TIMEOUT_SECONDS
    ) as response:
        body: bytes = response.read(JWKS_MAX_BYTES + 1)
    if len(body) > JWKS_MAX_BYTES:
        raise JWKSUnavailableError("JWKS document too large")
    data = json.loads(body)
    if not isinstance(data, dict):
        raise JWKSUnavailableError("JWKS document is not a JSON object")
    return data


def parse_jwks(data: Mapping[str, Any]) -> dict[str, PyJWK]:
    """Usable asymmetric signing keys by ``kid``; everything else is ignored."""
    raw_keys = data.get("keys")
    if not isinstance(raw_keys, list):
        raise JWKSUnavailableError("JWKS document has no 'keys' list")
    keys: dict[str, PyJWK] = {}
    for raw in raw_keys:
        if not isinstance(raw, dict):
            continue
        kid = raw.get("kid")
        if not isinstance(kid, str) or not kid:
            continue
        if raw.get("use") not in (None, "sig") or raw.get("kty") not in ("RSA", "EC"):
            continue  # drops encryption keys and symmetric ("oct") keys
        if raw.get("alg") is not None and raw.get("alg") not in ALLOWED_ALGORITHMS:
            continue
        try:
            jwk = PyJWK(raw)
        except (jwt.PyJWTError, ValueError, TypeError):
            continue
        if jwk.algorithm_name in ALLOWED_ALGORITHMS:
            keys[kid] = jwk
    return keys


class JWKSCache:
    """Thread-safe JWKS cache with TTL and a coalesced, rate-limited forced refresh."""

    def __init__(
        self,
        url: str,
        ttl_seconds: float,
        *,
        fetcher: JwksFetcher = fetch_jwks,
        clock: Callable[[], float] = time.monotonic,
        min_refresh_interval_seconds: float = FORCED_REFRESH_MIN_INTERVAL_SECONDS,
    ) -> None:
        self._url = url
        self._ttl = ttl_seconds
        self._fetcher = fetcher
        self._clock = clock
        self._min_interval = min_refresh_interval_seconds
        self._lock = threading.Lock()
        self._keys: dict[str, PyJWK] = {}
        self._expires_at: float | None = None
        self._retry_after: float | None = None  # back-off after a failed fetch
        self._last_forced: float | None = None
        self.fetch_count = 0

    def _refresh_locked(self, now: float) -> None:
        if self._retry_after is not None and now < self._retry_after:
            if not self._keys:
                raise JWKSUnavailableError("no signing keys available")
            return
        self.fetch_count += 1
        try:
            keys = parse_jwks(self._fetcher(self._url))
        except (JWKSUnavailableError, OSError, ValueError) as exc:
            logger.warning("jwks refresh failed", extra={"error_type": type(exc).__name__})
            self._retry_after = now + self._min_interval
            if not self._keys:
                raise JWKSUnavailableError("no signing keys available") from None
            return  # keep serving the previously fetched keys
        self._keys = keys
        self._expires_at = now + self._ttl
        self._retry_after = None

    def get_signing_key(self, kid: str) -> PyJWK | None:
        with self._lock:  # concurrent misses wait here and reuse one refresh
            now = self._clock()
            if self._expires_at is None or now >= self._expires_at:
                self._refresh_locked(now)
            key = self._keys.get(kid)
            if key is None and (
                self._last_forced is None or now - self._last_forced >= self._min_interval
            ):
                self._last_forced = now  # single forced refresh per window
                self._refresh_locked(now)
                key = self._keys.get(kid)
            return key


def extract_bearer_token(authorization: str | None) -> str:
    if not authorization:
        raise TokenRejectedError("missing_authorization")
    scheme, _, credentials = authorization.partition(" ")
    token = credentials.strip()
    if scheme.lower() != "bearer" or not token or " " in token:
        raise TokenRejectedError("malformed_authorization")
    if len(token) > MAX_TOKEN_LENGTH:
        raise TokenRejectedError("token_too_long")
    return token


class TokenVerifier:
    def __init__(self, *, jwks: JWKSCache, issuer: str, audience: str) -> None:
        self._jwks = jwks
        self._issuer = issuer
        self._audience = audience

    def verify(self, token: str) -> AuthenticatedUser:
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError:
            raise TokenRejectedError("malformed_token") from None
        alg = header.get("alg")
        if alg not in ALLOWED_ALGORITHMS:
            raise TokenRejectedError("unsupported_algorithm")
        kid = header.get("kid")
        if not isinstance(kid, str) or not kid:
            raise TokenRejectedError("missing_kid")

        jwk = self._jwks.get_signing_key(kid)
        if jwk is None:
            raise TokenRejectedError("unknown_kid")
        if jwk.algorithm_name != alg:
            raise TokenRejectedError("key_algorithm_mismatch")

        try:
            claims: dict[str, Any] = jwt.decode(
                token,
                key=jwk.key,
                algorithms=[alg],
                audience=self._audience,
                issuer=self._issuer,
                options={"require": ["exp", "iss", "aud", "sub"]},
            )
        except jwt.PyJWTError as exc:
            raise TokenRejectedError(_decode_failure_reason(exc)) from None
        return AuthenticatedUser(user_id=_subject_uuid(claims.get("sub")))


_DECODE_FAILURES: tuple[tuple[type[jwt.PyJWTError], str], ...] = (
    (jwt.ExpiredSignatureError, "expired"),
    (jwt.InvalidAudienceError, "invalid_audience"),
    (jwt.InvalidIssuerError, "invalid_issuer"),
    (jwt.InvalidSignatureError, "invalid_signature"),
    (jwt.MissingRequiredClaimError, "missing_claim"),
)


def _decode_failure_reason(exc: jwt.PyJWTError) -> str:
    for exc_type, reason in _DECODE_FAILURES:
        if isinstance(exc, exc_type):
            return reason
    return "invalid_token"


def _subject_uuid(sub: object) -> UUID:
    """``sub`` must be a canonical UUID string (Supabase user id)."""
    if not isinstance(sub, str):
        raise TokenRejectedError("invalid_subject")
    try:
        user_id = UUID(sub)
    except ValueError:
        raise TokenRejectedError("invalid_subject") from None
    if str(user_id) != sub.lower():
        raise TokenRejectedError("invalid_subject")
    return user_id
