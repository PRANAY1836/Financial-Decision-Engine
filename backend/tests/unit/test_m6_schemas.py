"""Milestone 6 request/response models: savings goals, EARMARK allocations, CSV import."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from app.api.v1.schemas.imports import CommitRequest, ImportBatchDetailResponse, ImportRowResponse
from app.api.v1.schemas.savings import (
    AllocationCreate,
    AllocationResponse,
    AllocationUpdate,
    SavingsGoalCreate,
    SavingsGoalResponse,
    SavingsGoalUpdate,
)
from app.repositories.savings import GoalTotalsRow
from app.services.csv_imports import BatchView
from app.services.savings import GoalSummary, summarize

IST = timezone(timedelta(hours=5, minutes=30))
STAMP = datetime(2026, 3, 15, 11, 30, tzinfo=IST)


def goal_body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {"name": "Emergency fund", "target_amount_inr": "300000.00"}
    body.update(overrides)
    return body


# --- goals -----------------------------------------------------------------------------------


def test_goal_create_minimal_and_full() -> None:
    minimal = SavingsGoalCreate.model_validate(goal_body())
    assert (minimal.name, minimal.target_amount_inr) == ("Emergency fund", Decimal("300000.00"))
    assert (minimal.target_date, minimal.dedicated_account_id, minimal.note) == (None, None, None)

    account = uuid.uuid4()
    full = SavingsGoalCreate.model_validate(
        goal_body(
            name="  Goa trip ",
            target_amount_inr="45000.5",
            target_date="2027-01-31",
            dedicated_account_id=str(account),
            note="  ",
        )
    )
    assert full.name == "Goa trip"
    assert full.target_amount_inr == Decimal("45000.50")
    assert full.target_date == date(2027, 1, 31)
    assert full.dedicated_account_id == account
    assert full.note is None  # blank note -> null


@pytest.mark.parametrize(
    "overrides",
    [
        {"name": ""},
        {"name": "   "},
        {"name": "x" * 121},
        {"target_amount_inr": "0"},
        {"target_amount_inr": "-1.00"},
        {"target_amount_inr": 1500.5},  # JSON float
        {"target_amount_inr": "1.234"},
        {"target_amount_inr": "1e5"},
        {"target_amount_inr": "1000000000000.00"},
        {"target_date": "1999-12-31"},
        {"target_date": "3000-01-01"},
        {"dedicated_account_id": "not-a-uuid"},
        {"note": "x" * 281},
        {"is_archived": True},  # not settable on create
        {"user_id": str(uuid.uuid4())},
        {"progress_pct": "10.00"},
    ],
)
def test_goal_create_rejects(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        SavingsGoalCreate.model_validate(goal_body(**overrides))


@pytest.mark.parametrize("missing", ["name", "target_amount_inr"])
def test_goal_create_requires(missing: str) -> None:
    body = goal_body()
    del body[missing]
    with pytest.raises(ValidationError):
        SavingsGoalCreate.model_validate(body)


def test_goal_name_length_boundary() -> None:
    assert SavingsGoalCreate.model_validate(goal_body(name="x" * 120)).name == "x" * 120


def test_goal_update_changes_and_nullable_fields() -> None:
    update = SavingsGoalUpdate.model_validate(
        {"target_date": None, "dedicated_account_id": None, "note": None, "is_archived": True}
    )
    assert update.changes() == {
        "dedicated_account_id": None,
        "is_archived": True,
        "note": None,
        "target_date": None,
    }
    assert SavingsGoalUpdate.model_validate({"note": " "}).changes() == {"note": None}


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"name": None},
        {"target_amount_inr": None},
        {"is_archived": None},
        {"target_amount_inr": "0.00"},
        {"name": " "},
        {"user_id": str(uuid.uuid4())},
        {"earmarked_total_inr": "1.00"},
    ],
)
def test_goal_update_rejects(body: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        SavingsGoalUpdate.model_validate(body)


def _goal(**overrides: Any) -> SimpleNamespace:
    values: dict[str, Any] = {
        "id": uuid.uuid4(),
        "name": "Laptop",
        "target_amount_inr": Decimal("90000.00"),
        "target_date": None,
        "dedicated_account_id": None,
        "is_archived": False,
        "note": None,
        "created_at": STAMP,
        "updated_at": STAMP,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


@pytest.mark.parametrize(
    ("planned", "completed", "earmarked", "progress"),
    [
        ("0.00", "0.00", "0.00", "0.00"),
        ("30000.00", "15000.00", "45000.00", "50.00"),
        ("0.00", "30000.00", "30000.00", "33.33"),
        ("0.00", "0.01", "0.01", "0.00"),
        ("0.00", "4.50", "4.50", "0.01"),  # 0.005 rounds half-up
        ("60000.00", "60000.00", "120000.00", "133.33"),  # never capped
    ],
)
def test_goal_summary_totals_and_progress(
    planned: str, completed: str, earmarked: str, progress: str
) -> None:
    goal = _goal()
    summary = summarize(GoalTotalsRow(goal, Decimal(planned), Decimal(completed)))  # type: ignore[arg-type]
    body = SavingsGoalResponse.from_summary(summary).model_dump(mode="json")
    assert (
        body["planned_total_inr"],
        body["completed_total_inr"],
        body["earmarked_total_inr"],
        body["progress_pct"],
    ) == (planned, completed, earmarked, progress)
    assert body["target_amount_inr"] == "90000.00"
    assert body["created_at"] == "2026-03-15T06:00:00Z"


def test_goal_summary_is_exact_decimal() -> None:
    summary = summarize(
        GoalTotalsRow(_goal(), Decimal("0.10"), Decimal("0.20"))  # type: ignore[arg-type]
    )
    assert isinstance(summary, GoalSummary)
    assert summary.earmarked_total_inr == Decimal("0.30")  # never 0.30000000000000004


# --- allocations -----------------------------------------------------------------------------


def test_allocation_create_defaults_to_earmark() -> None:
    allocation = AllocationCreate.model_validate(
        {"allocation_date": "2026-04-01", "amount_inr": "5000"}
    )
    assert allocation.allocation_mode == "EARMARK"
    assert allocation.amount_inr == Decimal("5000.00")
    assert allocation.source_account_id is None
    explicit = AllocationCreate.model_validate(
        {"allocation_date": "2026-04-01", "amount_inr": "1.00", "allocation_mode": "EARMARK"}
    )
    assert explicit.allocation_mode == "EARMARK"


@pytest.mark.parametrize(
    "overrides",
    [
        {"allocation_mode": "TRANSFER"},
        {"allocation_mode": "earmark"},
        {"allocation_mode": None},
        {"amount_inr": "0"},
        {"amount_inr": "-5.00"},
        {"amount_inr": 5.5},
        {"allocation_date": "2026-02-30"},
        {"allocation_date": None},
        {"status": "COMPLETED"},  # new allocations are always PLANNED
        {"goal_id": str(uuid.uuid4())},
        {"source_account_id": "x"},
    ],
)
def test_allocation_create_rejects(overrides: dict[str, Any]) -> None:
    body: dict[str, Any] = {"allocation_date": "2026-04-01", "amount_inr": "5000.00"}
    body.update(overrides)
    with pytest.raises(ValidationError):
        AllocationCreate.model_validate(body)


@pytest.mark.parametrize("status", ["PLANNED", "COMPLETED", "SKIPPED"])
def test_allocation_update_status(status: str) -> None:
    assert AllocationUpdate.model_validate({"status": status}).changes() == {"status": status}


def test_allocation_update_nullable_fields() -> None:
    update = AllocationUpdate.model_validate({"source_account_id": None, "note": None})
    assert update.changes() == {"note": None, "source_account_id": None}


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"status": "VOIDED"},
        {"status": None},
        {"amount_inr": None},
        {"allocation_date": None},
        {"allocation_mode": "EARMARK"},  # the mode never changes
        {"goal_id": str(uuid.uuid4())},
    ],
)
def test_allocation_update_rejects(body: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        AllocationUpdate.model_validate(body)


def test_allocation_response() -> None:
    row = SimpleNamespace(
        id=uuid.uuid4(),
        goal_id=uuid.uuid4(),
        source_account_id=None,
        allocation_mode="EARMARK",
        allocation_date=date(2026, 4, 1),
        amount_inr=Decimal("5000.5"),
        status="PLANNED",
        note=None,
        created_at=STAMP,
        updated_at=STAMP,
    )
    body = AllocationResponse.model_validate(row).model_dump(mode="json")
    assert body["amount_inr"] == "5000.50"
    assert body["allocation_mode"] == "EARMARK"
    assert body["updated_at"] == "2026-03-15T06:00:00Z"


# --- CSV import ------------------------------------------------------------------------------


def test_commit_request() -> None:
    assert CommitRequest.model_validate({}).skip_row_ids == []
    ids = [uuid.uuid4(), uuid.uuid4()]
    assert CommitRequest.model_validate({"skip_row_ids": [str(i) for i in ids]}).skip_row_ids == ids


@pytest.mark.parametrize(
    "body",
    [
        {"skip_row_ids": ["nope"]},
        {"skip_row_ids": None},
        {"skip_row_ids": "abc"},
        {"rows": []},
        {"skip_row_ids": [str(uuid.uuid4())] * 2001},
    ],
)
def test_commit_request_rejects(body: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        CommitRequest.model_validate(body)


def _row(**overrides: Any) -> SimpleNamespace:
    values: dict[str, Any] = {
        "id": uuid.uuid4(),
        "row_number": 1,
        "row_fingerprint": "a" * 64,
        "status": "VALID",
        "parsed_txn_date": date(2026, 3, 1),
        "parsed_txn_type": "EXPENSE",
        "parsed_amount_inr": Decimal("125000.5"),
        "parsed_merchant_or_title": "Swiggy",
        "parsed_category_id": None,
        "error_message": None,
        "created_transaction_id": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_import_row_response_money_and_errors() -> None:
    valid = ImportRowResponse.model_validate(_row()).model_dump(mode="json")
    assert valid["parsed_amount_inr"] == "125000.50"
    error = ImportRowResponse.model_validate(
        _row(
            status="ERROR",
            parsed_txn_date=None,
            parsed_txn_type=None,
            parsed_amount_inr=None,
            parsed_merchant_or_title=None,
            error_message="Title is missing.",
        )
    ).model_dump(mode="json")
    assert (error["parsed_amount_inr"], error["error_message"]) == (None, "Title is missing.")


def test_import_batch_detail_response() -> None:
    batch = SimpleNamespace(
        id=uuid.uuid4(),
        account_id=uuid.uuid4(),
        filename="march.csv",
        file_sha256="b" * 64,
        status="COMMITTED",
        total_rows=1,
        valid_rows=1,
        duplicate_rows=0,
        error_rows=0,
        imported_rows=1,
        committed_at=STAMP,
        created_at=STAMP,
        updated_at=datetime(2026, 3, 15, 6, 0, tzinfo=UTC),
    )
    view = BatchView(batch, [_row(status="IMPORTED", created_transaction_id=uuid.uuid4())])  # type: ignore[arg-type, list-item]
    body = ImportBatchDetailResponse.from_view(view).model_dump(mode="json")
    assert body["committed_at"] == "2026-03-15T06:00:00Z"
    assert [r["status"] for r in body["rows"]] == ["IMPORTED"]
    assert set(body) == {
        "id",
        "account_id",
        "filename",
        "file_sha256",
        "status",
        "total_rows",
        "valid_rows",
        "duplicate_rows",
        "error_rows",
        "imported_rows",
        "committed_at",
        "created_at",
        "updated_at",
        "rows",
    }
