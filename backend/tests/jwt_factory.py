"""Ephemeral signing keys, a fake JWKS endpoint and a JWT minting helper for tests.

Keys are generated per test session and never written to disk.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import threading
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from jwt.algorithms import ECAlgorithm, RSAAlgorithm

from tests.conftest import TEST_SUPABASE_URL

TEST_ISSUER = f"{TEST_SUPABASE_URL}/auth/v1"
TEST_AUDIENCE = "authenticated"


@dataclass(frozen=True)
class SigningKey:
    kid: str
    alg: str
    private_key: rsa.RSAPrivateKey | ec.EllipticCurvePrivateKey
    public_jwk: dict[str, Any]


def rsa_signing_key(kid: str = "rsa-key-1") -> SigningKey:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = RSAAlgorithm.to_jwk(private_key.public_key(), as_dict=True)
    jwk.update(kid=kid, alg="RS256", use="sig")
    return SigningKey(kid, "RS256", private_key, jwk)


def ec_signing_key(kid: str = "ec-key-1") -> SigningKey:
    private_key = ec.generate_private_key(ec.SECP256R1())
    jwk = ECAlgorithm.to_jwk(private_key.public_key(), as_dict=True)
    jwk.update(kid=kid, alg="ES256", use="sig")
    return SigningKey(kid, "ES256", private_key, jwk)


def jwks_document(*keys: SigningKey) -> dict[str, Any]:
    return {"keys": [dict(key.public_jwk) for key in keys]}


def claims(
    sub: str | None = None, *, lifetime_seconds: int = 300, **overrides: Any
) -> dict[str, Any]:
    now = int(time.time())
    values: dict[str, Any] = {
        "sub": sub or str(uuid.uuid4()),
        "iss": TEST_ISSUER,
        "aud": TEST_AUDIENCE,
        "iat": now,
        "exp": now + lifetime_seconds,
        "role": "authenticated",
        "email": "person@example.test",
    }
    values.update(overrides)
    return {k: v for k, v in values.items() if v is not None}


def mint(key: SigningKey, payload: Mapping[str, Any], *, kid: str | None = None) -> str:
    return jwt.encode(
        dict(payload), key.private_key, algorithm=key.alg, headers={"kid": kid or key.kid}
    )


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _segments(header: Mapping[str, Any], payload: Mapping[str, Any]) -> str:
    return (
        _b64(json.dumps(dict(header)).encode())
        + "."
        + _b64(json.dumps(dict(payload), separators=(",", ":")).encode())
    )


def unsigned_token(payload: Mapping[str, Any], kid: str) -> str:
    """``alg: none`` token with an empty signature segment."""
    return _segments({"alg": "none", "typ": "JWT", "kid": kid}, payload) + "."


def hs256_token(payload: Mapping[str, Any], kid: str, secret: bytes) -> str:
    """Hand-rolled HS256 token (e.g. the classic public-key-as-HMAC-secret confusion)."""
    signing_input = _segments({"alg": "HS256", "typ": "JWT", "kid": kid}, payload)
    signature = hmac.new(secret, signing_input.encode("ascii"), hashlib.sha256).digest()
    return signing_input + "." + _b64(signature)


def tamper_payload(token: str, **changes: Any) -> str:
    """Replace claims in the payload while keeping the original signature."""
    header, payload, signature = token.split(".")
    decoded = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    decoded.update(changes)
    return f"{header}.{_b64(json.dumps(decoded).encode())}.{signature}"


@dataclass
class FakeJwksEndpoint:
    """In-process stand-in for ``{SUPABASE_URL}/auth/v1/.well-known/jwks.json``."""

    keys: list[SigningKey]
    calls: list[str] = field(default_factory=list)
    fail: bool = False
    delay_seconds: float = 0.0
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def __call__(self, url: str) -> Mapping[str, Any]:
        with self._lock:
            self.calls.append(url)
        if self.delay_seconds:
            time.sleep(self.delay_seconds)
        if self.fail:
            raise OSError("simulated JWKS outage")
        return jwks_document(*self.keys)
