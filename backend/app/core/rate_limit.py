"""In-process rate limiting (Milestone 12; no Redis, per the frozen MVP exclusions).

A deterministic sliding-window-log limiter: each key keeps the timestamps of
its accepted requests inside the window; a request is refused when the window
already holds ``limit`` of them. The caller is identified by the **verified**
JWT subject (the token is verified locally against the cached JWKS, exactly as
the route dependency does); a missing, invalid or unverifiable token falls back
to the client address, so unauthenticated floods are limited per address and a
forged ``sub`` can neither dodge nor trigger anyone else's limit.

State lives in one process (one worker): with several API instances each
enforces its own limits, which is the accepted MVP trade-off (see
``docs/DEPLOYMENT.md``). A refused request returns the standard error envelope
with ``error.code = "RATE_LIMITED"`` and an integer ``Retry-After`` >= 1.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.auth import JWKSUnavailableError, TokenRejectedError, extract_bearer_token
from app.core.errors import REQUEST_ID_HEADER, error_body
from app.core.logging import request_id_ctx

logger = logging.getLogger("app.rate_limit")

Tier = Literal["general", "write_heavy", "deletion"]
MAX_TRACKED_KEYS = 50_000


@dataclass(frozen=True)
class RateLimitPolicy:
    limit: int
    window_seconds: int


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    retry_after_seconds: int = 0


class SlidingWindowRateLimiter:
    """Thread-safe sliding-window log keyed by an opaque string."""

    def __init__(
        self,
        policies: dict[Tier, RateLimitPolicy],
        *,
        clock: Callable[[], float] = time.monotonic,
        max_keys: int = MAX_TRACKED_KEYS,
    ) -> None:
        self._policies = dict(policies)
        self._clock = clock
        self._max_keys = max_keys
        self._lock = threading.Lock()
        self._hits: OrderedDict[tuple[Tier, str], deque[float]] = OrderedDict()

    def policy(self, tier: Tier) -> RateLimitPolicy:
        return self._policies[tier]

    def check(self, tier: Tier, key: str) -> RateLimitDecision:
        policy = self._policies[tier]
        now = self._clock()
        cutoff = now - policy.window_seconds
        bucket_key = (tier, key)
        with self._lock:
            hits = self._hits.get(bucket_key)
            if hits is None:
                hits = deque()
                self._hits[bucket_key] = hits
            else:
                self._hits.move_to_end(bucket_key)
            while hits and hits[0] <= cutoff:
                hits.popleft()
            if len(hits) >= policy.limit:
                retry = math.ceil(hits[0] + policy.window_seconds - now)
                return RateLimitDecision(False, max(1, retry))
            hits.append(now)
            while len(self._hits) > self._max_keys:  # evict the least recently used key
                self._hits.popitem(last=False)
            return RateLimitDecision(True)

    def reset(self) -> None:
        """Forget every counter (test hook)."""
        with self._lock:
            self._hits.clear()


def classify(method: str, path: str, api_prefix: str) -> Tier | None:
    """The tier of a request, or ``None`` when it is not limited (health, docs, CORS preflight)."""
    if method == "OPTIONS" or not path.startswith(f"{api_prefix}/"):
        return None
    route = path[len(api_prefix) :].rstrip("/")
    if route == "/health":
        return None
    if method == "POST":
        if route == "/me/deletion":
            return "deletion"
        if route == "/imports/csv/preview" or (
            route.startswith("/imports/csv/") and route.endswith("/commit")
        ):
            return "write_heavy"
        if route.startswith("/simulator/") and (
            route.endswith("/evaluate") or route == "/simulator/scenarios"
        ):
            return "write_heavy"
    return "general"


def _client_address(scope: Scope) -> str:
    client = scope.get("client")
    return str(client[0]) if client else "unknown"


class RateLimitMiddleware:
    """Pure ASGI middleware: 429 before any route, auth or database work."""

    def __init__(self, app: ASGIApp, *, api_prefix: str) -> None:
        self.app = app
        self._api_prefix = api_prefix

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        starlette_app = scope["app"]
        limiter: SlidingWindowRateLimiter | None = getattr(
            starlette_app.state, "rate_limiter", None
        )
        tier = classify(scope["method"], scope["path"], self._api_prefix)
        if limiter is None or tier is None:
            await self.app(scope, receive, send)
            return

        decision = limiter.check(tier, self._identity(scope, starlette_app))
        if decision.allowed:
            await self.app(scope, receive, send)
            return

        request_id = scope.get("state", {}).get("request_id") or request_id_ctx.get()
        logger.info("rate limit exceeded", extra={"tier": tier, "path": scope["path"]})
        headers = {"Retry-After": str(decision.retry_after_seconds)}
        if request_id:
            headers[REQUEST_ID_HEADER] = request_id
        response = JSONResponse(
            status_code=429,
            content=error_body(
                "RATE_LIMITED",
                "Too many requests. Please retry later.",
                {"retry_after_seconds": decision.retry_after_seconds},
                request_id,
            ),
            headers=headers,
        )
        await response(scope, receive, send)

    @staticmethod
    def _identity(scope: Scope, starlette_app: ASGIApp) -> str:
        raw = None
        for name, value in scope.get("headers", []):
            if name == b"authorization":
                raw = value.decode("latin-1")
                break
        if raw is not None:
            verifier = starlette_app.state.token_verifier  # type: ignore[attr-defined]
            try:
                return f"user:{verifier.verify(extract_bearer_token(raw)).user_id}"
            except (TokenRejectedError, JWKSUnavailableError):
                pass
        return f"ip:{_client_address(scope)}"
