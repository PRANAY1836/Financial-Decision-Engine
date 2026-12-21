"""FastAPI application factory.

Run locally from backend/:

    uv run uvicorn app.main:create_app --factory --reload
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import API_V1_PREFIX, api_router
from app.core.auth import JWKSCache, JwksFetcher, TokenVerifier, fetch_jwks
from app.core.config import Settings, get_settings
from app.core.errors import REQUEST_ID_HEADER, register_error_handlers
from app.core.logging import configure_logging
from app.core.middleware import RequestContextMiddleware
from app.db.session import create_db_engine, create_session_factory
from app.services.idempotency import IDEMPOTENCY_KEY_HEADER, IDEMPOTENCY_REPLAYED_HEADER


def create_app(
    settings: Settings | None = None, *, jwks_fetcher: JwksFetcher | None = None
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)
    engine = create_db_engine(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        engine.dispose()

    is_production = settings.app_env == "production"
    app = FastAPI(
        title="Financial Decision Engine API",
        version="0.1.0",
        lifespan=lifespan,
        docs_url=None if is_production else f"{API_V1_PREFIX}/docs",
        redoc_url=None,
        openapi_url=None if is_production else f"{API_V1_PREFIX}/openapi.json",
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = create_session_factory(engine)
    app.state.token_verifier = TokenVerifier(
        jwks=JWKSCache(
            settings.jwks_url,
            settings.jwks_cache_ttl_seconds,
            fetcher=jwks_fetcher or fetch_jwks,
        ),
        issuer=settings.jwt_issuer,
        audience=settings.supabase_jwt_audience,
    )

    register_error_handlers(app)

    # Middleware order: the last added is the outermost. CORS sits inside the
    # request-context middleware so every response, preflights included,
    # carries X-Request-ID.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_allowed_origins),
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            REQUEST_ID_HEADER,
            IDEMPOTENCY_KEY_HEADER,
        ],
        expose_headers=[REQUEST_ID_HEADER, IDEMPOTENCY_REPLAYED_HEADER],
        max_age=600,
    )
    app.add_middleware(RequestContextMiddleware)

    app.include_router(api_router, prefix=API_V1_PREFIX)
    return app
