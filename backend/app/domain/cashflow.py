"""Pure deterministic cash-flow projection: anchor replay and the dual daily curves (Milestone 7).

No I/O, no clock, no floats, no AI: ``Decimal`` and ``datetime`` only. The
caller passes ``as_of`` (an aware UTC instant) and the profile timezone; ``d0``
is the local date of ``as_of`` in that timezone. The service layer loads the
caller's rows inside the RLS-bound transaction and :func:`project` turns them
into curves.

1. Anchor and replay up to ``d0`` (ADR-0001, ADR-0004, ADR-0009), per active
   (non-archived) account:

   * Anchor: the latest snapshot with ``normalized_effective_at <= as_of``,
     ordered by ``(normalized_effective_at, cutoff_rank, created_at, id)``
     descending. No anchor: start from ``0.00`` and report ``missing_snapshot``.
   * Every non-voided transaction on the account is resolved against the
     anchor. An explicit ``snapshot_transaction_decisions`` row for
     ``(anchor, transaction)`` always wins (``INCLUDED_IN_SNAPSHOT`` -> already
     in the balance, skip; ``EXCLUDED_FROM_SNAPSHOT`` -> apply). Otherwise:
     ``txn_date < snapshot_date`` skip; ``txn_date > snapshot_date`` apply;
     same day: ``START_OF_DAY`` apply, ``END_OF_DAY`` skip,
     ``AS_OF_TIMESTAMP`` apply iff ``txn_time_at > normalized_effective_at``.
     A same-day transaction with no ``txn_time_at`` under ``AS_OF_TIMESTAMP``
     is *ambiguous*: it is left out (the snapshot may already contain it) and
     its id is reported. With no anchor every transaction applies.
   * Pending asymmetry: ``POSTED`` applies its signed effect (``DEBIT`` -,
     ``CREDIT`` +); ``PENDING`` applies only a ``DEBIT``; a ``PENDING`` credit
     counts only once it is ``POSTED``.
   * Applied transactions dated on or before ``d0`` form the account's current
     balance; those dated after ``d0`` (future-dated) are projected flows on
     their ``txn_date``.
   * ``SETTLED_MANUAL_NO_TXN`` occurrences (money that moved with no
     transaction) add one synthetic signed event (``EXPENSE`` -,
     ``INCOME`` +, ``settled_amount_inr``) unless the anchor already covers it:
     it applies when there is no anchor, when ``settled_date >
     snapshot_date``, or when ``settled_date == snapshot_date`` under
     ``START_OF_DAY``. ``settled_date <= d0`` is enforced when settling, so the
     event lands in the current balance; a later date (only possible after a
     timezone change) is projected on ``settled_date``.

2. Scheduled occurrences (ADR-0004, ADR-0005): only ``PENDING`` occurrences on
   active accounts are projected.

   * ``EXPENSE`` on ``expected_date``; overdue (``expected_date < d0``) rolls
     onto ``d0`` without limit and is counted (``> 30`` days late is also
     *severely* overdue).
   * ``INCOME`` on ``expected_date`` when its certainty is included
     (``CONFIRMED_ONLY``: ``CONFIRMED``; ``INCLUDE_ESTIMATED``: ``CONFIRMED``
     and ``ESTIMATED``, and the result says so). Overdue income is never added
     (it did not arrive); it is only counted, whatever its certainty.

3. Daily curves (ADR-0002, ADR-0003, ADR-0006) for every day ``d`` in
   ``d0 .. d0 + lookahead_end_day`` where ``lookahead_end_day =
   min(horizon_days + 7, 372)``:

   * ``opening(d0)`` = sum of the active accounts' current balances;
     ``opening(d)`` = ``closing(d - 1)``.
   * Outflows before inflows: ``trough_liquid = opening - outflows``,
     ``closing_liquid = trough_liquid + inflows``.
   * ``E_cum(d)`` = sum of ``EARMARK`` allocations (``PLANNED`` or
     ``COMPLETED``) on non-archived goals dated on or before ``d``. Earmarks
     never move cash: they lower ``U``, never ``L``.
     ``trough_unencumbered = trough_liquid - E_cum``,
     ``closing_unencumbered = closing_liquid - E_cum``.
   * ``same_day_collision(d)``: outflows and inflows on the same day, the
     unencumbered trough below the safety buffer and the unencumbered close at
     or above it (the day only looks safe because the inflow is counted).
   * Transfer legs dated after ``d0`` move money between the user's own
     accounts: per account they are ordinary outflows/inflows, but in the
     aggregate curve only each day's *net* transfer effect counts (a transfer
     between two active accounts is neutral; one to an archived account is an
     outflow).

4. Per account, over ``d0 .. d0 + horizon_days`` with the same ordering:
   the minimum projected trough, its earliest date and ``has_account_shortfall``
   (minimum ``< 0``), so a shortfall on one account is visible even when the
   aggregate stays positive.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Final, Literal, get_args
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.domain.snapshot_rules import FreshnessStatus, classify_freshness, resolve_anchor

ZERO: Final = Decimal("0.00")
CENT: Final = Decimal("0.01")
MIN_HORIZON_DAYS: Final = 1
MAX_HORIZON_DAYS: Final = 365
CLIFF_LOOKAHEAD_DAYS: Final = 7
MAX_LOOKAHEAD_DAY: Final = 372
SEVERELY_OVERDUE_AFTER_DAYS: Final = 30

IncomeCertaintyMode = Literal["CONFIRMED_ONLY", "INCLUDE_ESTIMATED"]
INCOME_CERTAINTY_MODES: Final = get_args(IncomeCertaintyMode)
INCLUDED_CERTAINTIES: Final[Mapping[str, frozenset[str]]] = {
    "CONFIRMED_ONLY": frozenset({"CONFIRMED"}),
    "INCLUDE_ESTIMATED": frozenset({"CONFIRMED", "ESTIMATED"}),
}
EARMARK_STATUSES: Final = frozenset({"PLANNED", "COMPLETED"})

INCLUDED_IN_SNAPSHOT: Final = "INCLUDED_IN_SNAPSHOT"
EXCLUDED_FROM_SNAPSHOT: Final = "EXCLUDED_FROM_SNAPSHOT"

FlowKind = Literal["SCHEDULED_EXPENSE", "FUTURE_TRANSACTION", "MANUAL_SETTLEMENT", "EARMARK"]
Resolution = Literal["APPLY", "COVERED", "AMBIGUOUS"]


# --- inputs ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AccountInput:
    id: UUID
    name: str
    account_type: str
    is_archived: bool = False


@dataclass(frozen=True, slots=True)
class SnapshotInput:
    id: UUID
    account_id: UUID
    balance_inr: Decimal
    boundary_mode: str  # START_OF_DAY, AS_OF_TIMESTAMP or END_OF_DAY
    cutoff_rank: int
    snapshot_date: date
    normalized_effective_at: datetime
    created_at: datetime


@dataclass(frozen=True, slots=True)
class TransactionInput:
    id: UUID
    account_id: UUID
    direction: str  # DEBIT or CREDIT
    amount_inr: Decimal  # > 0; the direction carries the sign
    txn_date: date
    status: str  # POSTED, PENDING or VOIDED
    title: str
    txn_time_at: datetime | None = None
    transfer_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class DecisionInput:
    snapshot_id: UUID
    transaction_id: UUID
    decision: str  # INCLUDED_IN_SNAPSHOT or EXCLUDED_FROM_SNAPSHOT


@dataclass(frozen=True, slots=True)
class OccurrenceInput:
    id: UUID
    account_id: UUID
    title: str
    occurrence_type: str  # EXPENSE or INCOME
    expected_date: date
    expected_amount_inr: Decimal
    status: str  # PENDING, SKIPPED, SETTLED_WITH_TXN or SETTLED_MANUAL_NO_TXN
    certainty: str | None = None  # INCOME only: CONFIRMED or ESTIMATED
    settled_date: date | None = None
    settled_amount_inr: Decimal | None = None


@dataclass(frozen=True, slots=True)
class EarmarkInput:
    id: UUID
    goal_id: UUID
    goal_name: str
    allocation_date: date
    amount_inr: Decimal
    status: str  # PLANNED, COMPLETED or SKIPPED
    goal_archived: bool = False


@dataclass(frozen=True, slots=True)
class CashflowInputs:
    accounts: Sequence[AccountInput]
    snapshots: Sequence[SnapshotInput] = ()
    transactions: Sequence[TransactionInput] = ()
    decisions: Sequence[DecisionInput] = ()
    occurrences: Sequence[OccurrenceInput] = ()
    earmarks: Sequence[EarmarkInput] = ()


@dataclass(frozen=True, slots=True)
class ProjectionParams:
    as_of: datetime  # timezone-aware
    profile_timezone: str  # IANA name
    horizon_days: int  # 1..365
    income_certainty: IncomeCertaintyMode
    safety_buffer_inr: Decimal  # >= 0

    def __post_init__(self) -> None:
        if self.as_of.tzinfo is None or self.as_of.utcoffset() is None:
            raise ValueError("as_of must be timezone-aware")
        try:
            ZoneInfo(self.profile_timezone)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError(f"unknown timezone {self.profile_timezone!r}") from None
        if not MIN_HORIZON_DAYS <= self.horizon_days <= MAX_HORIZON_DAYS:
            raise ValueError(f"horizon_days must be {MIN_HORIZON_DAYS}..{MAX_HORIZON_DAYS}")
        if self.income_certainty not in INCOME_CERTAINTY_MODES:
            raise ValueError(f"income_certainty must be one of {INCOME_CERTAINTY_MODES}")
        if not self.safety_buffer_inr.is_finite() or self.safety_buffer_inr < 0:
            raise ValueError("safety_buffer_inr must be a non-negative amount")


# --- outputs ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class FlowItem:
    """One projected outflow or earmark (candidates for STS binding drivers)."""

    kind: FlowKind
    source_id: UUID
    account_id: UUID | None  # None for an earmark
    title: str
    date: date  # where it lands in the projection (an earmark: its allocation date)
    amount_inr: Decimal  # > 0
    is_overdue: bool = False


@dataclass(frozen=True, slots=True)
class CurvePoint:
    date: date
    opening_liquid_inr: Decimal
    outflows_inr: Decimal
    inflows_inr: Decimal
    trough_liquid_inr: Decimal
    closing_liquid_inr: Decimal
    earmarked_cumulative_inr: Decimal
    trough_unencumbered_inr: Decimal
    closing_unencumbered_inr: Decimal
    same_day_collision: bool


@dataclass(frozen=True, slots=True)
class AccountProjection:
    account_id: UUID
    name: str
    account_type: str
    anchor_snapshot_id: UUID | None
    missing_snapshot: bool
    freshness_status: FreshnessStatus
    snapshot_age_days: int | None
    current_liquid_balance_inr: Decimal
    min_projected_liquid_balance_inr: Decimal
    min_balance_date: date
    has_account_shortfall: bool
    ambiguous_same_day_txn_ids: tuple[UUID, ...]


@dataclass(frozen=True, slots=True)
class OverdueCounts:
    overdue_expense_count: int = 0
    severely_overdue_expense_count: int = 0
    overdue_income_count: int = 0


@dataclass(frozen=True, slots=True)
class Projection:
    params: ProjectionParams
    d0: date
    lookahead_end_day: int
    includes_estimated_income: bool
    points: tuple[CurvePoint, ...]  # d0 .. d0 + lookahead_end_day
    accounts: tuple[AccountProjection, ...]
    outflow_items: tuple[FlowItem, ...]
    earmark_items: tuple[FlowItem, ...]
    overdue: OverdueCounts

    @property
    def horizon_points(self) -> tuple[CurvePoint, ...]:
        """``d0 .. d0 + horizon_days`` (``horizon_days + 1`` points)."""
        return self.points[: self.params.horizon_days + 1]

    @property
    def lookahead_points(self) -> tuple[CurvePoint, ...]:
        """``d0 + horizon_days + 1 .. d0 + lookahead_end_day`` (the cliff window)."""
        return self.points[self.params.horizon_days + 1 :]

    @property
    def current_liquid_balance_inr(self) -> Decimal:
        return self.points[0].opening_liquid_inr

    @property
    def earmarked_at_d0_inr(self) -> Decimal:
        return self.points[0].earmarked_cumulative_inr

    @property
    def same_day_collision_count(self) -> int:
        return sum(1 for point in self.horizon_points if point.same_day_collision)


# --- rules -----------------------------------------------------------------------------------


def local_d0(as_of: datetime, profile_timezone: str) -> date:
    """``d0``: the local date of ``as_of`` in the profile timezone."""
    return as_of.astimezone(ZoneInfo(profile_timezone)).date()


def lookahead_end_day(horizon_days: int) -> int:
    """Last projected day offset: the horizon plus the 7-day cliff window, capped at 372."""
    return min(horizon_days + CLIFF_LOOKAHEAD_DAYS, MAX_LOOKAHEAD_DAY)


def _same_day_resolution(txn: TransactionInput, anchor: SnapshotInput) -> Resolution:
    if anchor.boundary_mode == "AS_OF_TIMESTAMP":
        if txn.txn_time_at is None:
            return "AMBIGUOUS"
        return "APPLY" if txn.txn_time_at > anchor.normalized_effective_at else "COVERED"
    return "APPLY" if anchor.boundary_mode == "START_OF_DAY" else "COVERED"


def resolve_boundary(
    txn: TransactionInput, anchor: SnapshotInput | None, decision: str | None
) -> Resolution:
    """Is ``txn`` already in ``anchor``'s balance (COVERED), to be applied, or ambiguous?"""
    if anchor is None:
        return "APPLY"
    if decision is not None:
        return "COVERED" if decision == INCLUDED_IN_SNAPSHOT else "APPLY"
    if txn.txn_date != anchor.snapshot_date:
        return "COVERED" if txn.txn_date < anchor.snapshot_date else "APPLY"
    return _same_day_resolution(txn, anchor)


def signed_effect(txn: TransactionInput) -> Decimal:
    """Pending asymmetry: a pending debit counts at once, a pending credit only once posted."""
    if txn.status == "VOIDED":
        return ZERO
    if txn.direction == "DEBIT":
        return -txn.amount_inr
    return txn.amount_inr if txn.status == "POSTED" else ZERO


def manual_settlement_applies(settled_date: date, anchor: SnapshotInput | None) -> bool:
    """A manual settlement counts unless the anchor snapshot already covers its date."""
    if anchor is None or settled_date > anchor.snapshot_date:
        return True
    return settled_date == anchor.snapshot_date and anchor.boundary_mode == "START_OF_DAY"


def _total(values: Iterable[Decimal]) -> Decimal:
    return sum(values, ZERO)


# --- projection ------------------------------------------------------------------------------


class _Ledger:
    """Mutable working state of one projection (never escapes :func:`project`)."""

    def __init__(self, params: ProjectionParams, d0: date, account_ids: Iterable[UUID]) -> None:
        self.params = params
        self.d0 = d0
        self.end = d0 + timedelta(days=lookahead_end_day(params.horizon_days))
        self.balance: dict[UUID, Decimal] = dict.fromkeys(account_ids, ZERO)
        self.account_flows: dict[UUID, dict[date, list[Decimal]]] = {a: {} for a in self.balance}
        self.outflows: dict[date, Decimal] = {}
        self.inflows: dict[date, Decimal] = {}
        self.transfer_net: dict[date, Decimal] = {}
        self.earmarks_on: dict[date, Decimal] = {}
        self.ambiguous: dict[UUID, list[UUID]] = {a: [] for a in self.balance}
        self.outflow_items: list[FlowItem] = []
        self.earmark_items: list[FlowItem] = []
        self.overdue_expense = 0
        self.severely_overdue_expense = 0
        self.overdue_income = 0

    def project_flow(
        self, account_id: UUID, day: date, signed: Decimal, *, transfer: bool = False
    ) -> bool:
        """Add a flow on ``day`` (``d0 <= day``); False if it falls after the window."""
        if day > self.end:
            return False
        flows = self.account_flows[account_id].setdefault(day, [ZERO, ZERO])
        if signed < 0:
            flows[0] -= signed
        else:
            flows[1] += signed
        if transfer:
            self.transfer_net[day] = self.transfer_net.get(day, ZERO) + signed
        elif signed < 0:
            self.outflows[day] = self.outflows.get(day, ZERO) - signed
        else:
            self.inflows[day] = self.inflows.get(day, ZERO) + signed
        return True

    def apply(self, account_id: UUID, day: date, signed: Decimal, *, transfer: bool) -> bool:
        """Dated on or before ``d0``: into the current balance; later: a projected flow."""
        if day <= self.d0:
            self.balance[account_id] += signed
            return True
        return self.project_flow(account_id, day, signed, transfer=transfer)

    def aggregate_flows(self, day: date) -> tuple[Decimal, Decimal]:
        outflows = self.outflows.get(day, ZERO)
        inflows = self.inflows.get(day, ZERO)
        net = self.transfer_net.get(day, ZERO)
        return (outflows - net, inflows) if net < 0 else (outflows, inflows + net)


def _replay_transactions(
    ledger: _Ledger,
    transactions: Iterable[TransactionInput],
    anchors: Mapping[UUID, SnapshotInput | None],
    decisions: Mapping[tuple[UUID, UUID], str],
) -> None:
    for txn in sorted(transactions, key=lambda t: (t.txn_date, str(t.id))):
        if txn.account_id not in ledger.balance or txn.status == "VOIDED":
            continue
        anchor = anchors[txn.account_id]
        decision = decisions.get((anchor.id, txn.id)) if anchor is not None else None
        resolution = resolve_boundary(txn, anchor, decision)
        if resolution == "AMBIGUOUS":
            ledger.ambiguous[txn.account_id].append(txn.id)
            continue
        effect = signed_effect(txn)
        if resolution == "COVERED" or effect == 0:
            continue
        transfer = txn.transfer_id is not None
        landed = ledger.apply(txn.account_id, txn.txn_date, effect, transfer=transfer)
        if landed and txn.txn_date > ledger.d0 and effect < 0 and not transfer:
            ledger.outflow_items.append(
                FlowItem(
                    "FUTURE_TRANSACTION", txn.id, txn.account_id, txn.title, txn.txn_date, -effect
                )
            )


def _apply_manual_settlement(
    ledger: _Ledger, occurrence: OccurrenceInput, anchor: SnapshotInput | None
) -> None:
    settled_date, amount = occurrence.settled_date, occurrence.settled_amount_inr
    if settled_date is None or amount is None:
        return
    if not manual_settlement_applies(settled_date, anchor):
        return
    signed = -amount if occurrence.occurrence_type == "EXPENSE" else amount
    landed = ledger.apply(occurrence.account_id, settled_date, signed, transfer=False)
    if landed and settled_date > ledger.d0 and signed < 0:
        ledger.outflow_items.append(
            FlowItem(
                "MANUAL_SETTLEMENT",
                occurrence.id,
                occurrence.account_id,
                occurrence.title,
                settled_date,
                amount,
            )
        )


def _project_pending_expense(ledger: _Ledger, occurrence: OccurrenceInput) -> None:
    overdue = occurrence.expected_date < ledger.d0
    if overdue:
        ledger.overdue_expense += 1
        if (ledger.d0 - occurrence.expected_date).days > SEVERELY_OVERDUE_AFTER_DAYS:
            ledger.severely_overdue_expense += 1
    day = ledger.d0 if overdue else occurrence.expected_date
    amount = occurrence.expected_amount_inr
    if ledger.project_flow(occurrence.account_id, day, -amount):
        ledger.outflow_items.append(
            FlowItem(
                "SCHEDULED_EXPENSE",
                occurrence.id,
                occurrence.account_id,
                occurrence.title,
                day,
                amount,
                is_overdue=overdue,
            )
        )


def _project_pending_income(ledger: _Ledger, occurrence: OccurrenceInput) -> None:
    if occurrence.expected_date < ledger.d0:
        ledger.overdue_income += 1  # never added: it did not arrive
        return
    included = INCLUDED_CERTAINTIES[ledger.params.income_certainty]
    if occurrence.certainty in included:
        ledger.project_flow(
            occurrence.account_id, occurrence.expected_date, occurrence.expected_amount_inr
        )


def _project_occurrences(
    ledger: _Ledger,
    occurrences: Iterable[OccurrenceInput],
    anchors: Mapping[UUID, SnapshotInput | None],
) -> None:
    for occurrence in sorted(occurrences, key=lambda o: (o.expected_date, str(o.id))):
        if occurrence.account_id not in ledger.balance:
            continue
        if occurrence.status == "SETTLED_MANUAL_NO_TXN":
            _apply_manual_settlement(ledger, occurrence, anchors[occurrence.account_id])
        elif occurrence.status == "PENDING" and occurrence.occurrence_type == "EXPENSE":
            _project_pending_expense(ledger, occurrence)
        elif occurrence.status == "PENDING" and occurrence.occurrence_type == "INCOME":
            _project_pending_income(ledger, occurrence)


def _project_earmarks(ledger: _Ledger, earmarks: Iterable[EarmarkInput]) -> None:
    for earmark in sorted(earmarks, key=lambda e: (e.allocation_date, str(e.id))):
        if earmark.goal_archived or earmark.status not in EARMARK_STATUSES:
            continue
        if earmark.allocation_date > ledger.end:
            continue
        day = max(earmark.allocation_date, ledger.d0)
        ledger.earmarks_on[day] = ledger.earmarks_on.get(day, ZERO) + earmark.amount_inr
        ledger.earmark_items.append(
            FlowItem(
                "EARMARK",
                earmark.id,
                None,
                earmark.goal_name,
                earmark.allocation_date,
                earmark.amount_inr,
            )
        )


def curve_point(
    day: date,
    opening: Decimal,
    flows: tuple[Decimal, Decimal],
    earmarked: Decimal,
    buffer: Decimal,
) -> CurvePoint:
    """One day of the dual curves; ``flows`` is ``(outflows, inflows)``, outflows first.

    Shared with the Purchase Impact Simulator (Milestone 8), which replays the
    same recurrence with its extra outflows.
    """
    outflows, inflows = flows
    trough = opening - outflows
    closing = trough + inflows
    trough_u, closing_u = trough - earmarked, closing - earmarked
    return CurvePoint(
        date=day,
        opening_liquid_inr=opening,
        outflows_inr=outflows,
        inflows_inr=inflows,
        trough_liquid_inr=trough,
        closing_liquid_inr=closing,
        earmarked_cumulative_inr=earmarked,
        trough_unencumbered_inr=trough_u,
        closing_unencumbered_inr=closing_u,
        same_day_collision=outflows > 0 and inflows > 0 and trough_u < buffer <= closing_u,
    )


def _curve(ledger: _Ledger) -> tuple[CurvePoint, ...]:
    buffer = ledger.params.safety_buffer_inr
    opening = _total(ledger.balance.values())
    earmarked = ZERO
    points: list[CurvePoint] = []
    for offset in range(lookahead_end_day(ledger.params.horizon_days) + 1):
        day = ledger.d0 + timedelta(days=offset)
        earmarked += ledger.earmarks_on.get(day, ZERO)
        point = curve_point(day, opening, ledger.aggregate_flows(day), earmarked, buffer)
        points.append(point)
        opening = point.closing_liquid_inr
    return tuple(points)


def _account_minimum(ledger: _Ledger, account_id: UUID) -> tuple[Decimal, date]:
    """Lowest intraday trough of one account over ``d0 .. d0 + horizon_days`` (earliest date)."""
    balance = ledger.balance[account_id]
    flows = ledger.account_flows[account_id]
    troughs: list[tuple[Decimal, date]] = []
    for offset in range(ledger.params.horizon_days + 1):
        day = ledger.d0 + timedelta(days=offset)
        outflows, inflows = flows.get(day, (ZERO, ZERO))
        troughs.append((balance - outflows, day))
        balance = balance - outflows + inflows
    return min(troughs)  # ties: the earliest date sorts first


def _account_projections(
    ledger: _Ledger,
    accounts: Sequence[AccountInput],
    anchors: Mapping[UUID, SnapshotInput | None],
) -> tuple[AccountProjection, ...]:
    result = []
    for account in accounts:
        anchor = anchors[account.id]
        freshness = classify_freshness(
            anchor.normalized_effective_at if anchor else None, ledger.params.as_of
        )
        lowest, lowest_date = _account_minimum(ledger, account.id)
        result.append(
            AccountProjection(
                account_id=account.id,
                name=account.name,
                account_type=account.account_type,
                anchor_snapshot_id=anchor.id if anchor else None,
                missing_snapshot=anchor is None,
                freshness_status=freshness.status,
                snapshot_age_days=freshness.age_days,
                current_liquid_balance_inr=ledger.balance[account.id],
                min_projected_liquid_balance_inr=lowest,
                min_balance_date=lowest_date,
                has_account_shortfall=lowest < 0,
                ambiguous_same_day_txn_ids=tuple(ledger.ambiguous[account.id]),
            )
        )
    return tuple(result)


def project(inputs: CashflowInputs, params: ProjectionParams) -> Projection:
    """Replay every active account to ``d0`` and project the daily L / U curves."""
    d0 = local_d0(params.as_of, params.profile_timezone)
    accounts = [a for a in inputs.accounts if not a.is_archived]
    ledger = _Ledger(params, d0, (a.id for a in accounts))
    anchors: dict[UUID, SnapshotInput | None] = {
        account.id: resolve_anchor(
            (s for s in inputs.snapshots if s.account_id == account.id), params.as_of
        )
        for account in accounts
    }
    for account_id, anchor in anchors.items():
        if anchor is not None:
            ledger.balance[account_id] = anchor.balance_inr
    decisions = {(d.snapshot_id, d.transaction_id): d.decision for d in inputs.decisions}

    _replay_transactions(ledger, inputs.transactions, anchors, decisions)
    _project_occurrences(ledger, inputs.occurrences, anchors)
    _project_earmarks(ledger, inputs.earmarks)

    return Projection(
        params=params,
        d0=d0,
        lookahead_end_day=lookahead_end_day(params.horizon_days),
        includes_estimated_income=params.income_certainty == "INCLUDE_ESTIMATED",
        points=_curve(ledger),
        accounts=_account_projections(ledger, accounts, anchors),
        outflow_items=tuple(ledger.outflow_items),
        earmark_items=tuple(ledger.earmark_items),
        overdue=OverdueCounts(
            overdue_expense_count=ledger.overdue_expense,
            severely_overdue_expense_count=ledger.severely_overdue_expense,
            overdue_income_count=ledger.overdue_income,
        ),
    )
