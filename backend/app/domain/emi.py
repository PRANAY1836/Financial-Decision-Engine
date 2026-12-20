"""Pure deterministic EMI schedules for the Purchase Impact Simulator (Milestone 8; ADR-0010).

No I/O, no clock, no floats, no AI: ``Decimal`` and ``date`` only. Every amount
is rounded ``ROUND_HALF_UP`` to whole paise (``0.01``) and the last instalment
is reconciled, so the principal repaid equals the financed principal exactly.

Inputs (:class:`EmiTerms`, the purchase amount and the purchase date):

* ``purchase_amount_inr > 0``; ``0 <= down_payment_inr < purchase_amount_inr``;
  ``processing_fee_inr >= 0``; all in whole paise.
* ``tenure_months`` (``n``) in ``1..120``.
* ``annual_interest_rate_pct`` in ``0..100`` with at most 3 decimals; the
  monthly rate is ``r = annual_interest_rate_pct / 1200``.
* ``apply_gst_on_interest``: 18% GST on each instalment's interest component,
  rounded per instalment (never on principal, never on the processing fee).

``F = purchase_amount_inr - down_payment_inr`` is the amount to finance.

Modes:

* ``REDUCING_BALANCE``: ``EMI = round(F * r * (1 + r)^n / ((1 + r)^n - 1))``
  (``round(F / n)`` at 0%). Each month ``interest = round(balance * r)`` and
  ``principal = EMI - interest``; no month pays more than ``balance +
  interest`` and the last month pays exactly ``balance + interest``. The
  half-paisa rounding of the EMI compounds at the monthly rate, so at extreme
  terms the last instalment can differ noticeably from the EMI, or the loan is
  repaid early and the remaining instalments are 0.00 (Rs 1,000.00 at 100%
  over 120 months is repaid in month 118).
* ``FLAT_RATE``: total interest ``I = round(F * r * n)`` (the rate always
  applies to the original amount). Each month repays ``round(F / n)`` of
  principal and ``round(I / n)`` of interest, never more than is left; the
  last month pays what is left of both.
* ``NO_COST_EMI`` (subvention): the customer pays ``F / n`` a month and the
  merchant pays the lender's interest as an upfront discount. The loan
  principal is the present value of ``F / n`` a month at ``r``:
  ``P_loan = round((F / n) * (1 - (1 + r)^-n) / r)`` (``F`` at 0%),
  ``subvention_discount = F - P_loan``, and the schedule is
  ``REDUCING_BALANCE`` on ``P_loan``.

Exactness: amounts are handled as whole paise and ``(1 + r)^n`` as the exact
ratio ``A^n / B^n`` with ``A = 1 200 000 + 1000 * pct`` and ``B = 1 200 000``,
inside a ``decimal`` context that traps every inexact or rounded step. Each
division rounds half-up from its exact quotient and remainder, so no result
depends on a working precision.

Instalment ``k`` (``1..n``) is due ``k`` calendar months after the purchase
date, the day clamped to the month's end
(:func:`app.domain.recurrence.add_months_clamped`).

Totals: ``total_outlay = down_payment + sum(instalments) + processing_fee +
sum(gst)`` and ``extra_cost_over_cash = total_outlay - purchase_amount``.
``financed_principal`` is the principal the schedule amortises (``P_loan`` for
``NO_COST_EMI``), so ``financed_principal + subvention_discount = F``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import (
    ROUND_HALF_UP,
    Context,
    Decimal,
    DivisionByZero,
    Inexact,
    InvalidOperation,
    Overflow,
    Rounded,
    localcontext,
)
from typing import Final, Literal, get_args

from app.domain.recurrence import add_months_clamped

EmiMode = Literal["REDUCING_BALANCE", "FLAT_RATE", "NO_COST_EMI"]
EMI_MODES: Final = get_args(EmiMode)

ZERO: Final = Decimal("0.00")
MIN_TENURE_MONTHS: Final = 1
MAX_TENURE_MONTHS: Final = 120
MAX_ANNUAL_RATE_PCT: Final = Decimal(100)
GST_RATE_PCT: Final = 18

# r = R / B with R = 1000 * pct (pct has at most 3 decimals) and B = 12 months * 100% * 1000.
_RATE_SCALE: Final = Decimal(1000)
_B: Final = Decimal(1_200_000)
_PAISE: Final = Decimal(100)
# Whole-number arithmetic only: any step that would round raises instead.
_EXACT: Final = Context(
    prec=2000,
    rounding=ROUND_HALF_UP,
    traps=[InvalidOperation, DivisionByZero, Overflow, Inexact, Rounded],
)


@dataclass(frozen=True, slots=True)
class EmiTerms:
    """How a purchase would be financed (the price is given separately)."""

    mode: EmiMode
    tenure_months: int  # 1..120
    annual_interest_rate_pct: Decimal  # 0..100, at most 3 decimals
    down_payment_inr: Decimal = ZERO  # >= 0 and below the purchase amount
    processing_fee_inr: Decimal = ZERO  # >= 0, paid upfront
    apply_gst_on_interest: bool = False

    def __post_init__(self) -> None:
        if self.mode not in EMI_MODES:
            raise ValueError(f"mode must be one of {EMI_MODES}")
        if isinstance(self.tenure_months, bool) or not (
            MIN_TENURE_MONTHS <= self.tenure_months <= MAX_TENURE_MONTHS
        ):
            raise ValueError(f"tenure_months must be {MIN_TENURE_MONTHS}..{MAX_TENURE_MONTHS}")
        _rate_units(self.annual_interest_rate_pct)
        _paise(self.down_payment_inr, "down_payment_inr")
        _paise(self.processing_fee_inr, "processing_fee_inr")


@dataclass(frozen=True, slots=True)
class EmiInstallment:
    number: int  # 1..n
    due_date: date
    opening_principal_inr: Decimal
    principal_inr: Decimal
    interest_inr: Decimal
    installment_inr: Decimal  # principal + interest
    gst_inr: Decimal  # 18% of the interest when GST applies, else 0.00
    total_payment_inr: Decimal  # installment + GST: the cash that leaves on due_date
    closing_principal_inr: Decimal


@dataclass(frozen=True, slots=True)
class EmiSchedule:
    """The full amortisation (up to 120 months), independent of any planning horizon."""

    terms: EmiTerms
    purchase_amount_inr: Decimal
    financed_principal_inr: Decimal  # amortised by the schedule (P_loan for NO_COST_EMI)
    subvention_discount_inr: Decimal  # NO_COST_EMI only; 0.00 otherwise
    monthly_installment_inr: Decimal  # the first (regular) instalment
    installments: tuple[EmiInstallment, ...]
    total_installments_inr: Decimal  # sum of instalments (principal + interest)
    total_interest_inr: Decimal
    total_gst_inr: Decimal
    total_outlay_inr: Decimal  # down payment + instalments + fee + GST
    extra_cost_over_cash_inr: Decimal  # total outlay - purchase amount

    @property
    def first_due_date(self) -> date:
        return self.installments[0].due_date

    @property
    def last_due_date(self) -> date:
        return self.installments[-1].due_date


# --- exact whole-paise arithmetic --------------------------------------------------------------

_Row = tuple[Decimal, Decimal]  # (principal, interest) of one month, in paise


def _whole(value: Decimal, message: str) -> Decimal:
    """``value`` as a whole number (exponent 0), or ValueError(message) if it has a fraction."""
    if value != value.to_integral_value():
        raise ValueError(message)
    return Decimal(int(value))


def _paise(amount: Decimal, what: str) -> Decimal:
    """A non-negative amount in whole paise (``12.34`` -> ``1234``)."""
    if not amount.is_finite() or amount < 0:
        raise ValueError(f"{what} must be a non-negative amount")
    with localcontext(_EXACT):
        return _whole(amount * _PAISE, f"{what} must be a whole number of paise")


def _rate_units(rate_pct: Decimal) -> Decimal:
    """``R = 1000 * pct`` as a whole number (``r = R / B``)."""
    if not rate_pct.is_finite() or not ZERO <= rate_pct <= MAX_ANNUAL_RATE_PCT:
        raise ValueError("annual_interest_rate_pct must be 0..100")
    with localcontext(_EXACT):
        return _whole(rate_pct * _RATE_SCALE, "annual_interest_rate_pct has at most 3 decimals")


def _rupees(paise: Decimal) -> Decimal:
    return paise.scaleb(-2)


def _div_half_up(numerator: Decimal, denominator: Decimal) -> Decimal:
    """``numerator / denominator`` rounded half-up to a whole number (whole, non-negative)."""
    quotient, remainder = divmod(numerator, denominator)
    return quotient + 1 if 2 * remainder >= denominator else quotient


def _annuity_installment(principal: Decimal, rate: Decimal, months: int) -> Decimal:
    """``round(P * r * (1 + r)^n / ((1 + r)^n - 1))``; ``round(P / n)`` at 0%."""
    if rate == 0:
        return _div_half_up(principal, Decimal(months))
    growth = (_B + rate) ** months
    return _div_half_up(principal * rate * growth, _B * (growth - _B**months))


def _no_cost_loan_principal(amount: Decimal, rate: Decimal, months: int) -> Decimal:
    """Present value of ``amount / n`` a month: ``round(F * B * (A^n - B^n) / (n * R * A^n))``."""
    if rate == 0:
        return amount
    growth = (_B + rate) ** months
    return _div_half_up(amount * _B * (growth - _B**months), months * rate * growth)


def _reducing_balance(principal: Decimal, rate: Decimal, months: int) -> list[_Row]:
    """One row per month; the last month clears the balance."""
    emi = _annuity_installment(principal, rate, months)
    balance = principal
    rows: list[_Row] = []
    for number in range(1, months + 1):
        interest = _div_half_up(balance * rate, _B)
        # emi >= interest always (rounding is monotonic and the balance only falls).
        paid = balance if number == months else min(emi, balance + interest) - interest
        rows.append((paid, interest))
        balance -= paid
    return rows


def _flat_rate(principal: Decimal, rate: Decimal, months: int) -> list[_Row]:
    """One row per month; the last month pays what is left of both."""
    principal_left = principal
    interest_left = _div_half_up(principal * rate * months, _B)
    principal_part = _div_half_up(principal, Decimal(months))
    interest_part = _div_half_up(interest_left, Decimal(months))
    rows: list[_Row] = []
    for number in range(1, months + 1):
        if number == months:
            paid, interest = principal_left, interest_left
        else:
            paid = min(principal_part, principal_left)
            interest = min(interest_part, interest_left)
        rows.append((paid, interest))
        principal_left -= paid
        interest_left -= interest
    return rows


def build_schedule(
    purchase_amount_inr: Decimal, terms: EmiTerms, purchase_date: date
) -> EmiSchedule:
    """The exact EMI schedule of ``terms`` for a purchase made on ``purchase_date``."""
    if not purchase_amount_inr.is_finite() or purchase_amount_inr <= 0:
        raise ValueError("purchase_amount_inr must be greater than 0")
    if terms.down_payment_inr >= purchase_amount_inr:
        raise ValueError("down_payment_inr must be below purchase_amount_inr")
    purchase = _paise(purchase_amount_inr, "purchase_amount_inr")
    down = _paise(terms.down_payment_inr, "down_payment_inr")
    fee = _paise(terms.processing_fee_inr, "processing_fee_inr")
    rate = _rate_units(terms.annual_interest_rate_pct)
    months = terms.tenure_months
    with localcontext(_EXACT):
        to_finance = purchase - down
        if terms.mode == "FLAT_RATE":
            financed = to_finance
            rows = _flat_rate(financed, rate, months)
        elif terms.mode == "NO_COST_EMI":
            financed = _no_cost_loan_principal(to_finance, rate, months)
            rows = _reducing_balance(financed, rate, months)
        else:
            financed = to_finance
            rows = _reducing_balance(financed, rate, months)

        installments: list[EmiInstallment] = []
        balance = financed
        for number, (paid, interest) in enumerate(rows, start=1):
            gst = (
                _div_half_up(interest * GST_RATE_PCT, _PAISE)
                if terms.apply_gst_on_interest
                else Decimal(0)
            )
            installments.append(
                EmiInstallment(
                    number=number,
                    due_date=add_months_clamped(purchase_date, number),
                    opening_principal_inr=_rupees(balance),
                    principal_inr=_rupees(paid),
                    interest_inr=_rupees(interest),
                    installment_inr=_rupees(paid + interest),
                    gst_inr=_rupees(gst),
                    total_payment_inr=_rupees(paid + interest + gst),
                    closing_principal_inr=_rupees(balance - paid),
                )
            )
            balance -= paid

        total_installments = sum((i.installment_inr for i in installments), ZERO)
        total_interest = sum((i.interest_inr for i in installments), ZERO)
        total_gst = sum((i.gst_inr for i in installments), ZERO)
        total_outlay = _rupees(down + fee) + total_installments + total_gst
        return EmiSchedule(
            terms=terms,
            purchase_amount_inr=_rupees(purchase),
            financed_principal_inr=_rupees(financed),
            subvention_discount_inr=_rupees(to_finance - financed),
            monthly_installment_inr=installments[0].installment_inr,
            installments=tuple(installments),
            total_installments_inr=total_installments,
            total_interest_inr=total_interest,
            total_gst_inr=total_gst,
            total_outlay_inr=total_outlay,
            extra_cost_over_cash_inr=total_outlay - _rupees(purchase),
        )
