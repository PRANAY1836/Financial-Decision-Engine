"""``Idempotency-Key`` support for the high-value write routes (Milestone 10).

Routes that accept the header depend on :data:`Idempotency` instead of
``ActiveProfile``. Without the header nothing changes: the profile is
provisioned and the deletion lockout checked in the request's transaction,
exactly as before, and the route returns its model as before.

With the header:

1. The profile is provisioned and the lockout checked (403 first) in a short
   committed transaction of its own, so the claim (T1, another transaction)
   can reference it even on a user's very first request.
2. The key is validated (422 ``INVALID_IDEMPOTENCY_KEY``).
3. :meth:`IdempotencyContext.respond` runs the protocol of
   :mod:`app.services.idempotency`. The request's own transaction is T2. The
   response is a ``JSONResponse`` built from the stored JSON body, so a replay
   (``Idempotency-Replayed: true``) is byte-for-byte the first response.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, TypeVar
from uuid import UUID

from fastapi import Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session, sessionmaker

from app.api.deps import CurrentUser, RlsSession
from app.db.rls import bind_rls_context
from app.models.user_profile import UserProfile
from app.services.idempotency import (
    IDEMPOTENCY_KEY_HEADER,
    IDEMPOTENCY_REPLAYED_HEADER,
    IdempotencyService,
    IdempotentRequest,
    request_hash,
    validate_key,
)
from app.services.profiles import ProfileService

ModelT = TypeVar("ModelT", bound=BaseModel)


def _canonical_path_params(raw: dict[str, str]) -> dict[str, str]:
    """UUID path ids in canonical form, so equivalent spellings hash alike."""
    params: dict[str, str] = {}
    for name, value in raw.items():
        try:
            params[name] = str(UUID(value))
        except ValueError:
            params[name] = value
    return params


def _route_template(request: Request) -> str:
    """The matched route's full template, e.g. ``/api/v1/transactions/{transaction_id}/void``.

    FastAPI keeps an including router's prefix out of ``route.path``; it is the
    part of the request path in front of the route rendered with its parameters.
    """
    route = request.scope.get("route")
    template = getattr(route, "path", None)
    if not isinstance(template, str):
        return request.url.path
    rendered = template.format(**request.path_params)
    path: str = request.scope.get("path", request.url.path)
    prefix = path[: -len(rendered)] if path.endswith(rendered) else ""
    return prefix + template


@dataclass(slots=True)
class IdempotencyContext:
    request: Request
    session: Session
    user_id: UUID
    profile: UserProfile
    key: str | None

    def respond(
        self, body: BaseModel | None, status_code: int, action: Callable[[], ModelT]
    ) -> ModelT | JSONResponse:
        """Run ``action`` once per key; without a key, exactly as before."""
        if self.key is None:
            return action()
        route_template = _route_template(self.request)
        method = self.request.method.upper()
        payload = body.model_dump(mode="json") if body is not None else None
        idempotent = IdempotentRequest(
            user_id=self.user_id,
            method=method,
            route_template=route_template,
            idempotency_key=self.key,
            request_hash=request_hash(
                method,
                route_template,
                _canonical_path_params(dict(self.request.path_params)),
                payload,
            ),
        )
        factory: sessionmaker[Session] = self.request.app.state.session_factory
        outcome = IdempotencyService(factory).execute(
            self.session,
            idempotent,
            lambda: (status_code, action().model_dump(mode="json")),
        )
        headers = {IDEMPOTENCY_REPLAYED_HEADER: "true"} if outcome.replayed else None
        return JSONResponse(content=outcome.body, status_code=outcome.status_code, headers=headers)


def get_idempotency_context(
    request: Request, user: CurrentUser, session: RlsSession
) -> IdempotencyContext:
    raw = request.headers.get(IDEMPOTENCY_KEY_HEADER)
    if raw is None:
        profile = ProfileService(session).get_active_profile(user.user_id)
        return IdempotencyContext(request, session, user.user_id, profile, None)
    factory: sessionmaker[Session] = request.app.state.session_factory
    with factory() as own, own.begin():
        bind_rls_context(own, user.user_id)
        ProfileService(own).get_active_profile(user.user_id)  # 403 before anything else
    key = validate_key(raw)
    # Committed above, so this only reads (READ COMMITTED: a new snapshot per statement).
    profile = ProfileService(session).get_active_profile(user.user_id)
    return IdempotencyContext(request, session, user.user_id, profile, key)


Idempotency = Annotated[IdempotencyContext, Depends(get_idempotency_context)]
