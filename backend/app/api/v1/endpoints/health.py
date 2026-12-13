"""GET /api/v1/health: liveness plus a live database round trip as fde_api_role."""

from __future__ import annotations

import logging
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import AppEnv, Settings
from app.core.errors import AppError, current_request_id
from app.db.session import check_database

logger = logging.getLogger("app.health")

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    status: Literal["ok"]
    database: Literal["connected"]
    environment: AppEnv
    request_id: str | None


def get_engine(request: Request) -> Engine:
    engine: Engine = request.app.state.engine
    return engine


def get_app_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


@router.get(
    "/health",
    response_model=HealthResponse,
    responses={503: {"description": "Database unreachable (standard error envelope)"}},
)
def health(
    request: Request,
    engine: Annotated[Engine, Depends(get_engine)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> HealthResponse:
    try:
        check_database(engine)
    except SQLAlchemyError as exc:
        # Log the exception class only: driver messages can contain host/user details.
        logger.warning("database health check failed", extra={"error_type": type(exc).__name__})
        raise AppError(
            status_code=503,
            code="DATABASE_UNAVAILABLE",
            message="Database connectivity check failed.",
        ) from None
    return HealthResponse(
        status="ok",
        database="connected",
        environment=settings.app_env,
        request_id=current_request_id(request),
    )
