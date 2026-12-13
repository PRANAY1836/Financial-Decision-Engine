"""Version 1 API router, mounted at /api/v1 (Architecture v1.3 foundation invariant)."""

from fastapi import APIRouter

from app.api.v1.endpoints import accounts, categories, health, me

API_V1_PREFIX = "/api/v1"

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(me.router)
api_router.include_router(accounts.router)
api_router.include_router(categories.router)
