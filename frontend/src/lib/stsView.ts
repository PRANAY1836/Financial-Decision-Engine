/**
 * Display helpers for the Safe-to-Spend overview (Milestone 7).
 *
 * The API sends every amount as an exact decimal string. The chart needs
 * numbers to place points, so `chartRows` converts with `Number()` for pixel
 * positions only; every label, tooltip and table cell formats the original
 * string with `formatINR`. No financial arithmetic happens on the client.
 */
import type { StsCurvePoint, StsDriverKind, StsResponse } from './apiClient.ts';

export interface ChartRow {
  date: string;
  liquid: number;
  unencumbered: number;
  liquidInr: string;
  unencumberedInr: string;
  lookahead: boolean;
}

function toRow(point: StsCurvePoint, lookahead: boolean): ChartRow {
  return {
    date: point.date,
    liquid: Number(point.trough_liquid_inr),
    unencumbered: Number(point.trough_unencumbered_inr),
    liquidInr: point.trough_liquid_inr,
    unencumberedInr: point.trough_unencumbered_inr,
    lookahead,
  };
}

/** The horizon days, then the 7-day cliff lookahead (flagged). */
export function chartRows(sts: StsResponse): ChartRow[] {
  return [
    ...sts.daily_curve.map((point) => toRow(point, false)),
    ...sts.lookahead_curve.map((point) => toRow(point, true)),
  ];
}

const DAY_FORMAT = new Intl.DateTimeFormat('en-IN', {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
  timeZone: 'UTC',
});
const SHORT_DAY_FORMAT = new Intl.DateTimeFormat('en-IN', {
  day: 'numeric',
  month: 'short',
  timeZone: 'UTC',
});

function utcDate(isoDate: string): Date {
  const [year, month, day] = isoDate.split('-').map(Number);
  return new Date(Date.UTC(year ?? 1970, (month ?? 1) - 1, day ?? 1));
}

/** "2026-03-20" -> "20 Mar 2026" (a calendar date: no timezone shift). */
export function formatDay(isoDate: string): string {
  return DAY_FORMAT.format(utcDate(isoDate));
}

/** "2026-03-20" -> "20 Mar" (chart axis ticks). */
export function formatShortDay(isoDate: string): string {
  return SHORT_DAY_FORMAT.format(utcDate(isoDate));
}

export const DRIVER_KIND_LABELS: Record<StsDriverKind, string> = {
  SCHEDULED_EXPENSE: 'Scheduled expense',
  FUTURE_TRANSACTION: 'Future-dated transaction',
  MANUAL_SETTLEMENT: 'Manual settlement',
  EARMARK: 'Savings earmark',
};

export const HORIZON_LABELS: Record<number, string> = {
  7: '7d',
  14: '14d',
  30: '30d',
  60: '60d',
  90: '90d',
  180: '180d',
  365: '365d',
};

type WarningKey = keyof StsResponse['warnings_summary'];

const WARNING_TEXT: Record<WarningKey, (count: number) => string> = {
  missing_snapshot_count: (n) => `${String(n)} account(s) have no balance snapshot yet`,
  stale_warning_count: (n) => `${String(n)} account balance(s) are 7+ days old`,
  stale_critical_count: (n) => `${String(n)} account balance(s) are 30+ days old`,
  overdue_expense_count: (n) => `${String(n)} overdue expense(s) are counted as due today`,
  severely_overdue_expense_count: (n) => `${String(n)} expense(s) are more than 30 days overdue`,
  overdue_income_count: (n) => `${String(n)} expected income(s) did not arrive and are not counted`,
  same_day_collision_count: (n) =>
    `${String(n)} day(s) dip below your buffer before same-day income arrives`,
  ambiguous_same_day_txn_count: (n) =>
    `${String(n)} transaction(s) on a snapshot day have no time and are left out`,
  account_shortfall_count: (n) => `${String(n)} account(s) are projected to go below ₹0`,
};

/** Human-readable lines for every non-zero warning count, in a fixed order. */
export function warningLines(sts: StsResponse): string[] {
  return (Object.keys(WARNING_TEXT) as WarningKey[])
    .filter((key) => sts.warnings_summary[key] > 0)
    .map((key) => WARNING_TEXT[key](sts.warnings_summary[key]));
}
