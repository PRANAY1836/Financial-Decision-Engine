"""Fenced two-transaction idempotency (Milestone 10, ADR-0009).

A mutating request that carries an ``Idempotency-Key`` header runs in two
transactions:

**T1, the committed claim** (its own RLS-bound session, committed at once):

1. ``INSERT ... ON CONFLICT (user_id, method, route_template, idempotency_key)
   DO NOTHING`` with a fresh ``claim_token``, ``status = 'IN_PROGRESS'``,
   ``locked_until = now() + 60 s`` and ``expires_at = now() + 24 h``. If a row
   was inserted, the claim is ours.
2. Otherwise the existing row is locked with ``SELECT ... FOR UPDATE NOWAIT``:

   - lock held by another transaction (SQLSTATE 55P03) -> 409
     ``IDEMPOTENCY_CONFLICT``;
   - unexpired ``COMPLETED``: a different ``request_hash`` -> 422
     ``IDEMPOTENCY_KEY_REUSED``; the same hash -> the stored response is
     replayed (no business write);
   - ``IN_PROGRESS`` with an active lease: a different hash -> 422
     ``IDEMPOTENCY_KEY_REUSED``; the same hash -> 409 ``IDEMPOTENCY_CONFLICT``;
   - expired (``expires_at <= now()``) or a stale lease (``IN_PROGRESS`` and
     ``locked_until <= now()``) -> re-claimed with a brand-new token, the new
     hash, a new lease and retention, and cleared response columns.

**T2, the fenced business write** (the request's own RLS-bound transaction):
the mutation runs, then ``UPDATE ... SET status = 'COMPLETED', ... WHERE id =
:id AND claim_token = :token AND status = 'IN_PROGRESS'``. If that updates no
row the claim was lost after its lease expired: the exception rolls T2 back
entirely and the caller gets 409 ``IDEMPOTENCY_CLAIM_LOST`` (no duplicate
write). If the mutation itself fails, T2 rolls back and the lease is released
(``locked_until = now()``) best-effort in a separate transaction, so the
caller may retry at once.

Every time comparison uses the database clock, like the guard trigger. The
``request_hash`` is the SHA-256 (hex) of a canonical JSON document of the
method, the route template, the sorted path parameters and the validated body
(sorted keys, compact separators, UTF-8).
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

from app.core.errors import AppError
from app.db.errors import sqlstate
from app.db.rls import bind_rls_context
from app.repositories.idempotency_keys import IdempotencyKeyRepository

logger = logging.getLogger("app.idempotency")

IDEMPOTENCY_KEY_HEADER = "Idempotency-Key"
IDEMPOTENCY_REPLAYED_HEADER = "Idempotency-Replayed"
MAX_KEY_LENGTH = 128
LOCK_NOT_AVAILABLE = "55P03"

JsonValue = Any  # str | int | bool | None | list[JsonValue] | dict[str, JsonValue]


def invalid_idempotency_key() -> AppError:
    return AppError(
        status_code=422,
        code="INVALID_IDEMPOTENCY_KEY",
        message=("Idempotency-Key must be 1 to 128 printable ASCII characters without whitespace."),
    )


def idempotency_conflict() -> AppError:
    return AppError(
        status_code=409,
        code="IDEMPOTENCY_CONFLICT",
        message="A request with this Idempotency-Key is still in progress; retry later.",
    )


def idempotency_key_reused() -> AppError:
    return AppError(
        status_code=422,
        code="IDEMPOTENCY_KEY_REUSED",
        message="This Idempotency-Key was already used with a different request.",
    )


def idempotency_claim_lost() -> AppError:
    return AppError(
        status_code=409,
        code="IDEMPOTENCY_CLAIM_LOST",
        message=(
            "This request's claim on its Idempotency-Key expired and was taken over; "
            "nothing was changed."
        ),
    )


def validate_key(raw: str) -> str:
    """1..128 printable, non-whitespace ASCII characters (0x21-0x7E), kept exactly as sent."""
    if not 1 <= len(raw) <= MAX_KEY_LENGTH or any(not 0x21 <= ord(ch) <= 0x7E for ch in raw):
        raise invalid_idempotency_key()
    return raw


def canonical_json(value: JsonValue) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def request_hash(
    method: str, route_template: str, path_params: Mapping[str, str], body: JsonValue
) -> str:
    document = {
        "method": method,
        "route_template": route_template,
        "path_params": dict(sorted(path_params.items())),
        "body": body,
    }
    return hashlib.sha256(canonical_json(document).encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class IdempotentRequest:
    user_id: UUID
    method: str
    route_template: str
    idempotency_key: str
    request_hash: str


@dataclass(frozen=True, slots=True)
class Claim:
    key_id: UUID
    claim_token: UUID


@dataclass(frozen=True, slots=True)
class StoredResponse:
    status_code: int
    body: JsonValue


@dataclass(frozen=True, slots=True)
class IdempotentOutcome:
    status_code: int
    body: JsonValue
    replayed: bool


class IdempotencyService:
    """Runs the protocol; T1 and the lease release use sessions of their own."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._factory = session_factory

    def claim(self, request: IdempotentRequest) -> Claim | StoredResponse:
        """T1: claim the key (committed) or decide what an existing claim means."""
        token = uuid.uuid4()
        with self._factory() as session, session.begin():
            bind_rls_context(session, request.user_id)
            keys = IdempotencyKeyRepository(session)
            inserted = keys.insert_claim(
                user_id=request.user_id,
                method=request.method,
                route_template=request.route_template,
                idempotency_key=request.idempotency_key,
                request_hash=request.request_hash,
                claim_token=token,
            )
            if inserted is not None:
                return Claim(key_id=inserted, claim_token=token)
            try:
                existing = keys.lock_existing(
                    user_id=request.user_id,
                    method=request.method,
                    route_template=request.route_template,
                    idempotency_key=request.idempotency_key,
                )
            except DBAPIError as exc:
                if sqlstate(exc) == LOCK_NOT_AVAILABLE:
                    raise idempotency_conflict() from None
                raise
            if existing is None:  # only if the row vanished; the API role cannot delete
                raise idempotency_conflict()
            if not existing.expired:
                if existing.status == "COMPLETED":
                    if existing.request_hash != request.request_hash:
                        raise idempotency_key_reused()
                    if existing.response_status is None:  # excluded by the CHECK
                        raise RuntimeError("completed idempotency key without a response")
                    return StoredResponse(existing.response_status, existing.response_body)
                if existing.lease_active:
                    if existing.request_hash != request.request_hash:
                        raise idempotency_key_reused()
                    raise idempotency_conflict()
            keys.reclaim(existing.id, request_hash=request.request_hash, claim_token=token)
            return Claim(key_id=existing.id, claim_token=token)

    def complete(
        self, session: Session, claim: Claim, *, status_code: int, body: JsonValue
    ) -> None:
        """T2: the fenced completion, in the same transaction as the business write."""
        updated = IdempotencyKeyRepository(session).complete(
            claim.key_id,
            claim_token=claim.claim_token,
            response_status=status_code,
            response_body=body,
        )
        if updated != 1:
            logger.warning("idempotency claim lost before completion")
            raise idempotency_claim_lost()

    def release(self, user_id: UUID, claim: Claim) -> None:
        """Best effort: end the lease after a failed business write so a retry need not wait."""
        try:
            with self._factory() as session, session.begin():
                bind_rls_context(session, user_id)
                IdempotencyKeyRepository(session).release(
                    claim.key_id, claim_token=claim.claim_token
                )
        except Exception:  # the lease still ends on its own after 60 seconds
            logger.warning("idempotency lease release failed", exc_info=True)

    def execute(
        self,
        session: Session,
        request: IdempotentRequest,
        action: Callable[[], tuple[int, JsonValue]],
    ) -> IdempotentOutcome:
        """T1, then the business write and the fenced completion in ``session`` (T2)."""
        claimed = self.claim(request)
        if isinstance(claimed, StoredResponse):
            return IdempotentOutcome(claimed.status_code, claimed.body, replayed=True)
        try:
            status_code, body = action()
        except BaseException:
            self.release(request.user_id, claimed)
            raise
        self.complete(session, claimed, status_code=status_code, body=body)
        return IdempotentOutcome(status_code, body, replayed=False)
