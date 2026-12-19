"""Request dependencies: authentication, RLS-bound DB session, deletion lockout.

Dependency order for every authenticated route::

    get_current_user  ->  get_rls_session  ->  get_active_profile

Authentication runs first, so an invalid token is rejected with 401 before a
database connection is taken from the pool.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.core.auth import (
    AuthenticatedUser,
    JWKSUnavailableError,
    TokenRejectedError,
    TokenVerifier,
    extract_bearer_token,
)
from app.core.errors import AppError
from app.db.errors import TRANSFER_INTEGRITY_VIOLATION_SQLSTATE, sqlstate
from app.db.rls import bind_rls_context
from app.models.user_profile import UserProfile
from app.services.errors import not_found
from app.services.profiles import ProfileService

logger = logging.getLogger("app.auth")


def unauthorized() -> AppError:
    return AppError(
        status_code=401,
        code="UNAUTHORIZED",
        message="Authentication required.",
        headers={"WWW-Authenticate": "Bearer"},
    )


def get_current_user(request: Request) -> AuthenticatedUser:
    verifier: TokenVerifier = request.app.state.token_verifier
    try:
        token = extract_bearer_token(request.headers.get("Authorization"))
        return verifier.verify(token)
    except TokenRejectedError as exc:
        # Only the reason code is logged; never the token or its claims.
        logger.info("authentication rejected", extra={"reason": exc.reason})
        raise unauthorized() from None
    except JWKSUnavailableError:
        logger.warning("authentication unavailable: no JWKS signing keys")
        raise AppError(
            status_code=503,
            code="AUTH_UNAVAILABLE",
            message="Authentication is temporarily unavailable.",
        ) from None


CurrentUser = Annotated[AuthenticatedUser, Depends(get_current_user)]


def get_rls_session(request: Request, user: CurrentUser) -> Iterator[Session]:
    """One transaction per request, bound to the caller before any query.

    The transaction commits when the endpoint returns and rolls back on any
    exception (including 403/422 errors raised by the endpoint).
    """
    factory: sessionmaker[Session] = request.app.state.session_factory
    try:
        with factory() as session, session.begin():
            try:
                bind_rls_context(session, user.user_id)
            except OperationalError:
                logger.warning("database unavailable for authenticated request")
                raise AppError(
                    status_code=503,
                    code="DATABASE_UNAVAILABLE",
                    message="Database is unavailable.",
                ) from None
            yield session
    except DBAPIError as exc:
        # The deferred transfer validator (ADR-0006) runs at COMMIT. The services
        # always write a transfer and both legs together, so reaching this is a
        # server bug; the whole transaction has already been rolled back.
        if sqlstate(exc) == TRANSFER_INTEGRITY_VIOLATION_SQLSTATE:
            logger.error("transfer integrity violation at commit; transaction rolled back")
            raise AppError(
                status_code=500,
                code="TRANSFER_INTEGRITY_VIOLATION",
                message="The transfer could not be saved consistently; nothing was changed.",
            ) from None
        raise


# scope="function": commit/rollback finishes before the response is sent, so
# a failed COMMIT can never be reported to the client as success.
RlsSession = Annotated[Session, Depends(get_rls_session, scope="function")]


def get_active_profile(user: CurrentUser, session: RlsSession) -> UserProfile:
    """Auto-provision the caller's profile and enforce the deletion lockout.

    Every authenticated route depends on this (directly or via a route
    dependency), so a user with ``deletion_requested_at`` set gets
    ``403 ACCOUNT_DELETION_IN_PROGRESS`` everywhere.
    """
    return ProfileService(session).get_active_profile(user.user_id)


ActiveProfile = Annotated[UserProfile, Depends(get_active_profile)]


def parse_resource_id(raw: str, resource: str) -> UUID:
    """Path ids: anything that is not a UUID is simply an unknown resource (404)."""
    try:
        return UUID(raw)
    except ValueError:
        raise not_found(resource) from None
