/**
 * Pure helpers for the Budgets tab: YYYY-MM months, limit input and the pace bar.
 *
 * Money stays a decimal string. The pace bar only needs whole percentages, so
 * it reads the integer part of the API's two-decimal ``utilization_pct`` and
 * the month progress is computed from whole days: no floating point anywhere.
 */
import { positiveAmount } from './transactionForm.ts';

const MONTH = /^(\d{4})-(0[1-9]|1[0-2])$/;

/** "2026-03-15" -> "2026-03". */
export function monthOf(isoDate: string): string {
  return isoDate.slice(0, 7);
}

export function isValidMonth(value: string): boolean {
  const match = MONTH.exec(value);
  if (!match) {
    return false;
  }
  const year = Number(match[1]);
  return year >= 2000 && year <= 2999;
}

export function shiftMonth(month: string, delta: number): string {
  const year = Number(month.slice(0, 4));
  const index = year * 12 + Number(month.slice(5, 7)) - 1 + delta;
  const nextYear = Math.floor(index / 12);
  const nextMonth = (index % 12) + 1;
  return `${String(nextYear).padStart(4, '0')}-${String(nextMonth).padStart(2, '0')}`;
}

export function daysInMonth(month: string): number {
  const year = Number(month.slice(0, 4));
  const monthNumber = Number(month.slice(5, 7));
  return new Date(Date.UTC(year, monthNumber, 0)).getUTCDate();
}

/** Whole percent of the month elapsed on ``today`` (0 before it starts, 100 after it ends). */
export function monthProgressPct(month: string, today: string): number {
  const current = monthOf(today);
  if (current < month) {
    return 0;
  }
  if (current > month) {
    return 100;
  }
  const day = Number(today.slice(8, 10));
  return Math.floor((day * 100) / daysInMonth(month));
}

/** Whole-number part of a "116.68"-style percentage, clamped to 0–100 for drawing. */
export function barWidthPct(utilizationPct: string): number {
  const whole = Number.parseInt(utilizationPct.split('.')[0] ?? '0', 10);
  if (Number.isNaN(whole) || whole < 0) {
    return 0;
  }
  return Math.min(whole, 100);
}

export type PaceStatus = 'over' | 'ahead' | 'on-track';

/** Over the limit, spending faster than the month is passing, or on track. */
export function paceStatus(
  budget: { is_over_budget: boolean; utilization_pct: string },
  progressPct: number,
): PaceStatus {
  if (budget.is_over_budget) {
    return 'over';
  }
  const whole = Number.parseInt(budget.utilization_pct.split('.')[0] ?? '0', 10);
  return whole > progressPct ? 'ahead' : 'on-track';
}

export type LimitResult = { ok: true; limitInr: string } | { ok: false; error: string };

export function buildBudgetLimit(raw: string): LimitResult {
  const amount = positiveAmount(raw);
  if (amount === null) {
    return {
      ok: false,
      error: 'Enter a monthly limit above zero, such as 12000 (at most 2 decimal places).',
    };
  }
  return { ok: true, limitInr: amount };
}
