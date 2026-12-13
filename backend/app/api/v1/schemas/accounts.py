"""Request/response models for accounts."""

from __future__ import annotations

from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StrictBool, StringConstraints, model_validator

from app.api.v1.schemas.common import UtcDateTime
from app.api.v1.schemas.snapshots import FreshnessStatus, SnapshotResponse
from app.services.accounts import AccountView

AccountType = Literal["BANK_SAVINGS", "BANK_CURRENT", "CASH", "WALLET"]
AccountName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class AccountCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: AccountName
    account_type: AccountType


class AccountUpdate(BaseModel):
    """PATCH body: any of ``name``, ``account_type``, ``is_archived`` (none may be null)."""

    model_config = ConfigDict(extra="forbid")

    name: AccountName | None = None
    account_type: AccountType | None = None
    is_archived: StrictBool | None = None

    @model_validator(mode="after")
    def _validate_presence(self) -> AccountUpdate:
        if not self.model_fields_set:
            raise ValueError("at least one updatable field is required")
        for name in self.model_fields_set:
            if getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self

    def changes(self) -> dict[str, Any]:
        return {name: getattr(self, name) for name in sorted(self.model_fields_set)}


class AccountResponse(BaseModel):
    id: UUID
    name: str
    account_type: AccountType
    currency_code: Literal["INR"]
    is_archived: bool
    created_at: UtcDateTime
    updated_at: UtcDateTime
    latest_snapshot: SnapshotResponse | None
    freshness_status: FreshnessStatus
    snapshot_age_days: int | None

    @classmethod
    def from_view(cls, view: AccountView) -> AccountResponse:
        account = view.account
        return cls(
            id=account.id,
            name=account.name,
            account_type=account.account_type,  # type: ignore[arg-type]  # DB CHECK
            currency_code="INR",
            is_archived=account.is_archived,
            created_at=account.created_at,
            updated_at=account.updated_at,
            latest_snapshot=(
                SnapshotResponse.model_validate(view.latest_snapshot)
                if view.latest_snapshot is not None
                else None
            ),
            freshness_status=view.freshness.status,
            snapshot_age_days=view.freshness.age_days,
        )
