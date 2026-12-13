"""Request/response models for categories."""

from __future__ import annotations

from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StrictBool, StringConstraints, model_validator

from app.api.v1.schemas.common import UtcDateTime

CategoryKind = Literal["EXPENSE", "INCOME"]
CategoryName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class CategoryCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: CategoryName
    kind: CategoryKind


class CategoryUpdate(BaseModel):
    """PATCH body: ``name`` and/or ``is_archived``. ``kind`` and ``is_system`` are fixed."""

    model_config = ConfigDict(extra="forbid")

    name: CategoryName | None = None
    is_archived: StrictBool | None = None

    @model_validator(mode="after")
    def _validate_presence(self) -> CategoryUpdate:
        if not self.model_fields_set:
            raise ValueError("at least one updatable field is required")
        for name in self.model_fields_set:
            if getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self

    def changes(self) -> dict[str, Any]:
        return {name: getattr(self, name) for name in sorted(self.model_fields_set)}


class CategoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    kind: CategoryKind
    is_system: bool
    is_archived: bool
    created_at: UtcDateTime
    updated_at: UtcDateTime
