"""Version 1 API router, mounted at /api/v1 (Architecture v1.3 foundation invariant)."""

from fastapi import APIRouter

from app.api.v1.endpoints import (
    account_deletion,
    accounts,
    alerts,
    audit_events,
    budgets,
    categories,
    health,
    imports,
    me,
    occurrences,
    recurring_rules,
    savings,
    simulator,
    snapshot_decisions,
    sts,
    transactions,
    transfers,
)

API_V1_PREFIX = "/api/v1"

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(me.router)
api_router.include_router(account_deletion.router)
api_router.include_router(accounts.router)
api_router.include_router(categories.router)
api_router.include_router(transactions.router)
api_router.include_router(transfers.router)
api_router.include_router(snapshot_decisions.router)
api_router.include_router(budgets.router)
api_router.include_router(recurring_rules.router)
api_router.include_router(occurrences.router)
api_router.include_router(savings.router)
api_router.include_router(savings.allocations_router)
api_router.include_router(imports.router)
api_router.include_router(sts.router)
api_router.include_router(simulator.router)
api_router.include_router(alerts.router)
api_router.include_router(audit_events.router)
