"""Client-safe domain errors shared by the Milestone 3 services."""

from __future__ import annotations

from app.core.errors import AppError


def not_found(resource: str) -> AppError:
    """Unknown, malformed and other-user ids all look the same (never 403)."""
    return AppError(status_code=404, code="NOT_FOUND", message=f"{resource} not found.")
