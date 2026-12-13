"""Expense / income categories (Milestone 3)."""

from __future__ import annotations

from fastapi import APIRouter, status

from app.api.deps import ActiveProfile, CurrentUser, RlsSession, parse_resource_id
from app.api.v1.schemas.categories import (
    CategoryCreate,
    CategoryKind,
    CategoryResponse,
    CategoryUpdate,
)
from app.services.categories import CategoryService

router = APIRouter(prefix="/categories", tags=["categories"])

_AUTH_ERRORS: dict[int | str, dict[str, str]] = {
    401: {"description": "Missing or invalid bearer token (standard error envelope)"},
    403: {"description": "ACCOUNT_DELETION_IN_PROGRESS (standard error envelope)"},
    422: {"description": "VALIDATION_ERROR (standard error envelope)"},
}
_NAME_CONFLICT: dict[int | str, dict[str, str]] = {
    409: {"description": "CATEGORY_NAME_CONFLICT (standard error envelope)"}
}


@router.get("", response_model=list[CategoryResponse], responses=_AUTH_ERRORS)
def list_categories(
    user: CurrentUser,
    session: RlsSession,
    _active: ActiveProfile,
    kind: CategoryKind | None = None,
    include_archived: bool = False,
) -> list[CategoryResponse]:
    categories = CategoryService(session).list_for_user(
        user.user_id, kind=kind, include_archived=include_archived
    )
    return [CategoryResponse.model_validate(c) for c in categories]


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=CategoryResponse,
    responses={**_AUTH_ERRORS, **_NAME_CONFLICT},
)
def create_category(
    body: CategoryCreate, user: CurrentUser, session: RlsSession, _active: ActiveProfile
) -> CategoryResponse:
    category = CategoryService(session).create(user.user_id, name=body.name, kind=body.kind)
    return CategoryResponse.model_validate(category)


@router.patch(
    "/{category_id}",
    response_model=CategoryResponse,
    responses={
        **_AUTH_ERRORS,
        **_NAME_CONFLICT,
        404: {"description": "NOT_FOUND: unknown category or another user's"},
    },
)
def update_category(
    category_id: str,
    body: CategoryUpdate,
    user: CurrentUser,
    session: RlsSession,
    _active: ActiveProfile,
) -> CategoryResponse:
    category = CategoryService(session).update(
        user.user_id, parse_resource_id(category_id, "Category"), body.changes()
    )
    return CategoryResponse.model_validate(category)
