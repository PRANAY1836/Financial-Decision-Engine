"""Recurring rules and their materialized occurrences (Milestone 5; ADR-0004, ADR-0005).

* A rule needs an active account (404 / 409 ACCOUNT_ARCHIVED) and, optionally,
  an active category whose kind equals ``rule_type`` (404 / 409
  CATEGORY_ARCHIVED / 422 CATEGORY_KIND_MISMATCH). INCOME rules carry
  ``certainty`` (CONFIRMED or ESTIMATED); EXPENSE rules never do.
* ``rule_type`` is fixed at creation. Rules are deactivated, never deleted.
* Materialization (on create and on every PATCH) is idempotent: the rule's
  dates in ``[max(anchor, d0 - 31d), d0 + 372d]`` are inserted as PENDING rows
  with ``ON CONFLICT DO NOTHING`` on ``(user_id, rule_id, expected_date)``.
* A PATCH touches only the rule's PENDING rows dated ``d0`` or later:
  - still on the schedule -> they follow the rule's new title, amount,
    account, category and certainty;
  - no longer on the schedule (cadence/anchor/end date changed, or the rule
    was deactivated) -> SKIPPED, with a ``settlement_note`` saying why.
  SKIPPED and settled rows, and overdue PENDING rows (before ``d0``), are
  never modified.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, Final
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.domain.recurrence import materialization_window, occurrence_dates
from app.models.recurring_rule import RecurringRule
from app.repositories.recurring_rules import RecurringRuleRepository
from app.repositories.scheduled_occurrences import ScheduledOccurrenceRepository
from app.services.errors import not_found
from app.services.references import ReferenceChecks

UPDATABLE_FIELDS: Final = frozenset(
    {
        "account_id",
        "category_id",
        "title",
        "amount_inr",
        "certainty",
        "cadence",
        "anchor_date",
        "end_date",
        "is_active",
        "note",
    }
)
# Columns a PENDING occurrence copies from its rule.
FOLLOWED_FIELDS: Final = ("account_id", "category_id", "title", "certainty")
SKIP_NOTE_DEACTIVATED: Final = "Skipped automatically: the recurring rule was deactivated."
SKIP_NOTE_RESCHEDULED: Final = "Skipped automatically: no longer on the rule's schedule."


def invalid(message: str) -> AppError:
    return AppError(status_code=422, code="VALIDATION_ERROR", message=message)


@dataclass(frozen=True, slots=True)
class NewRecurringRule:
    account_id: UUID
    title: str
    rule_type: str
    amount_inr: Decimal
    cadence: str
    anchor_date: date
    category_id: UUID | None = None
    certainty: str | None = None
    end_date: date | None = None
    note: str | None = None


@dataclass(frozen=True, slots=True)
class MaterializationResult:
    created: int
    updated: int
    skipped: int


class RecurringRuleService:
    def __init__(self, session: Session) -> None:
        self._rules = RecurringRuleRepository(session)
        self._occurrences = ScheduledOccurrenceRepository(session)
        self._refs = ReferenceChecks(session)

    def create(
        self, user_id: UUID, data: NewRecurringRule, *, today: date
    ) -> tuple[RecurringRule, MaterializationResult]:
        self._check_certainty(data.rule_type, data.certainty)
        self._refs.active_account(user_id, data.account_id)
        if data.category_id is not None:
            self._refs.category_of_kind(user_id, data.category_id, data.rule_type, "rule")
        rule = self._rules.create(
            user_id,
            {
                "account_id": data.account_id,
                "category_id": data.category_id,
                "title": data.title,
                "rule_type": data.rule_type,
                "amount_inr": data.amount_inr,
                "certainty": data.certainty,
                "cadence": data.cadence,
                "anchor_date": data.anchor_date,
                "end_date": data.end_date,
                "note": data.note,
            },
        )
        return rule, self._materialize(user_id, rule, today=today)

    def list_for_user(self, user_id: UUID, *, include_inactive: bool) -> list[RecurringRule]:
        return self._rules.list_for_user(user_id, include_inactive=include_inactive)

    def get(self, user_id: UUID, rule_id: UUID) -> RecurringRule:
        rule = self._rules.get(user_id, rule_id)
        if rule is None:
            raise not_found("Recurring rule")
        return rule

    def update(
        self, user_id: UUID, rule_id: UUID, changes: dict[str, Any], *, today: date
    ) -> tuple[RecurringRule, MaterializationResult]:
        unexpected = set(changes) - UPDATABLE_FIELDS
        if unexpected:
            raise ValueError(f"not updatable: {sorted(unexpected)}")
        rule = self._rules.get(user_id, rule_id, lock=True)
        if rule is None:
            raise not_found("Recurring rule")

        merged = {name: changes.get(name, getattr(rule, name)) for name in UPDATABLE_FIELDS}
        if "certainty" in changes:
            self._check_certainty(rule.rule_type, merged["certainty"])
        if merged["end_date"] is not None and merged["end_date"] < merged["anchor_date"]:
            raise invalid("end_date must be on or after anchor_date.")
        if "account_id" in changes and changes["account_id"] != rule.account_id:
            self._refs.active_account(user_id, changes["account_id"])
        category_id = changes.get("category_id")
        if category_id is not None and category_id != rule.category_id:
            self._refs.category_of_kind(user_id, category_id, rule.rule_type, "rule")

        updated = self._rules.update(user_id, rule_id, changes) if changes else rule
        if updated is None:  # pragma: no cover - the row is locked above
            raise not_found("Recurring rule")
        return updated, self._materialize(user_id, updated, today=today)

    def _materialize(
        self, user_id: UUID, rule: RecurringRule, *, today: date
    ) -> MaterializationResult:
        window_start, window_end = materialization_window(rule.anchor_date, today)
        pending = self._occurrences.pending_for_rule_from(user_id, rule.id, today)

        # Membership check reaches far enough to cover every existing PENDING row.
        check_end = max([window_end, *(o.expected_date for o in pending)])
        scheduled: set[date] = set()
        if rule.is_active:
            scheduled = set(
                occurrence_dates(
                    rule.cadence,
                    rule.anchor_date,
                    window_start=min(window_start, today),
                    window_end=check_end,
                    end_date=rule.end_date,
                )
            )

        follow = {name: getattr(rule, name) for name in FOLLOWED_FIELDS}
        follow["expected_amount_inr"] = rule.amount_inr
        stale = [
            o.id
            for o in pending
            if o.expected_date in scheduled
            and any(getattr(o, name) != value for name, value in follow.items())
        ]
        dropped = [o.id for o in pending if o.expected_date not in scheduled]
        self._occurrences.update(user_id, stale, follow)
        self._occurrences.update(
            user_id,
            dropped,
            {
                "status": "SKIPPED",
                "settlement_note": (
                    SKIP_NOTE_RESCHEDULED if rule.is_active else SKIP_NOTE_DEACTIVATED
                ),
            },
        )

        to_insert = sorted(d for d in scheduled if window_start <= d <= window_end)
        created = self._occurrences.insert_missing_for_rule(
            user_id,
            rule.id,
            to_insert,
            {"occurrence_type": rule.rule_type, "status": "PENDING", **follow},
        )
        return MaterializationResult(created=created, updated=len(stale), skipped=len(dropped))

    @staticmethod
    def _check_certainty(rule_type: str, certainty: str | None) -> None:
        if rule_type == "INCOME" and certainty is None:
            raise invalid("INCOME rules need certainty CONFIRMED or ESTIMATED.")
        if rule_type == "EXPENSE" and certainty is not None:
            raise invalid("EXPENSE rules cannot have a certainty.")
