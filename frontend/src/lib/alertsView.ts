/**
 * Display helpers for the Financial Early Warning Alerts tab (Milestone 9).
 *
 * The server writes every title, explanation and next step, and sends every figure as typed
 * evidence. This module only chooses labels and formats each value from its exact string: no
 * arithmetic happens on the client.
 */
import {
  ALERT_CATEGORIES,
  type AlertCategory,
  type AlertEvidence,
  type AlertSeverity,
  type AlertsSummary,
  type FinancialAlert,
} from './apiClient.ts';
import { formatINR } from './formatters.ts';
import { formatDay } from './stsView.ts';

export const SEVERITY_LABELS: Record<AlertSeverity, string> = {
  CRITICAL: 'Critical',
  WARNING: 'Warning',
  INFO: 'Info',
};

/** Status colours always travel with an icon and a word, never colour alone. */
export const SEVERITY_ICONS: Record<AlertSeverity, string> = {
  CRITICAL: '⛔',
  WARNING: '⚠',
  INFO: 'ℹ',
};

export const SEVERITY_BADGE_CLASSES: Record<AlertSeverity, string> = {
  CRITICAL: 'bg-rose-500/20 text-rose-300 ring-rose-500/30',
  WARNING: 'bg-amber-500/20 text-amber-200 ring-amber-500/30',
  INFO: 'bg-sky-500/20 text-sky-300 ring-sky-500/30',
};

export const SEVERITY_CARD_CLASSES: Record<AlertSeverity, string> = {
  CRITICAL: 'border-l-rose-600',
  WARNING: 'border-l-amber-500',
  INFO: 'border-l-sky-600',
};

export const CATEGORY_LABELS: Record<AlertCategory, string> = {
  SHORTFALL: 'Cash shortfall',
  BUFFER_BREACH: 'Below safety buffer',
  HORIZON_CLIFF: 'Horizon cliff',
  ACCOUNT_SHORTFALL: 'Account shortfall',
  SAME_DAY_COLLISION: 'Same-day dip',
  STALE_SNAPSHOT: 'Stale balance',
  OVERDUE_BILL: 'Overdue bill',
  OVERDUE_INCOME: 'Overdue income',
  POTENTIAL_DOUBLE_COUNT: 'Possible double count',
  BUDGET_PACE: 'Budget pace',
};

const EVIDENCE_LABELS: Record<string, string> = {
  min_liquid_balance_inr: 'Lowest liquid cash',
  min_liquid_date: 'Lowest liquid cash on',
  shortfall_inr: 'Below ₹0 by',
  min_unencumbered_balance_inr: 'Lowest unencumbered cash',
  binding_trough_date: 'Tightest day',
  safety_buffer_inr: 'Safety buffer',
  shortfall_below_buffer_inr: 'Below buffer by',
  cliff_date: 'Cliff date',
  lookahead_min_unencumbered_inr: 'Lowest unencumbered cash after horizon',
  safe_to_spend_inr: 'Safe to spend today',
  projected_unencumbered_after_sts_inr: 'That day, after spending it all',
  cliff_safe_sts_inr: 'Safe to spend including lookahead',
  lookahead_start_date: 'Lookahead from',
  lookahead_end_date: 'Lookahead to',
  account_name: 'Account',
  min_projected_liquid_balance_inr: 'Lowest projected balance',
  min_balance_date: 'Lowest on',
  current_liquid_balance_inr: 'Balance now',
  date: 'Date',
  outflows_inr: 'Going out',
  inflows_inr: 'Coming in',
  trough_unencumbered_inr: 'Lowest point that day',
  closing_unencumbered_inr: 'End of day',
  freshness_status: 'Freshness',
  missing_snapshot: 'No snapshot',
  snapshot_age_days: 'Snapshot age (days)',
  snapshot_date: 'Snapshot date',
  title: 'Item',
  expected_date: 'Expected on',
  expected_amount_inr: 'Expected amount',
  days_overdue: 'Days overdue',
  reason: 'Reason',
  transaction_title: 'Transaction',
  occurrence_title: 'Scheduled item',
  txn_date: 'Transaction date',
  amount_inr: 'Amount',
  match_score: 'Match score (of 100)',
  txn_amount_inr: 'Transaction amount',
  category_name: 'Category',
  month: 'Month',
  limit_inr: 'Limit',
  spent_inr: 'Spent so far',
  remaining_inr: 'Left',
  spent_pct: 'Used',
  projected_month_end_inr: 'Month end at this pace',
  day_of_month: 'Day of month',
  days_in_month: 'Days in month',
};

const TEXT_VALUES: Record<string, string> = {
  AMBIGUOUS_SAME_DAY_TXN: 'Untimed transaction on a snapshot day',
  LIKELY_DUPLICATE_OCCURRENCE: 'Pending item matches a recorded transaction',
  FRESH: 'Fresh',
  WARNING: 'Stale (7+ days)',
  CRITICAL: 'Critical (30+ days)',
  MISSING: 'No snapshot',
};

const DRIVER_KEY = /^binding_driver_(\d+)_(title|amount_inr)$/;

/** A readable label for an evidence key; unknown keys fall back to their words. */
export function evidenceLabel(key: string): string {
  const known = EVIDENCE_LABELS[key];
  if (known !== undefined) {
    return known;
  }
  const driver = DRIVER_KEY.exec(key);
  if (driver) {
    const rank = driver[1] ?? '';
    return driver[2] === 'title' ? `Top outflow ${rank}` : `Top outflow ${rank} amount`;
  }
  const words = key.replace(/_inr$/, '').replaceAll('_', ' ');
  return words.charAt(0).toUpperCase() + words.slice(1);
}

const MONTH_FORMAT = new Intl.DateTimeFormat('en-IN', {
  month: 'long',
  year: 'numeric',
  timeZone: 'UTC',
});

/** "2026-03" -> "March 2026". */
export function formatMonth(isoMonth: string): string {
  const [year, month] = isoMonth.split('-').map(Number);
  return MONTH_FORMAT.format(new Date(Date.UTC(year ?? 1970, (month ?? 1) - 1, 1)));
}

/** The exact value of one evidence item, formatted for reading. */
export function formatEvidenceValue(item: AlertEvidence): string {
  const { kind, value } = item;
  if (value === null) {
    return '—';
  }
  if (typeof value === 'boolean') {
    return value ? 'Yes' : 'No';
  }
  if (typeof value === 'number') {
    return String(value);
  }
  switch (kind) {
    case 'INR':
      return formatINR(value);
    case 'PERCENT':
      return `${value}%`;
    case 'DATE':
      return formatDay(value);
    case 'MONTH':
      return formatMonth(value);
    default:
      return TEXT_VALUES[value] ?? value;
  }
}

/** The facts shown on a card: everything except internal ids. */
export function visibleEvidence(alert: FinancialAlert): AlertEvidence[] {
  return alert.evidence.filter((item) => item.kind !== 'ID');
}

/** Internal ids (account, transaction, occurrence, ...), shown on request. */
export function referenceEvidence(alert: FinancialAlert): AlertEvidence[] {
  return alert.evidence.filter((item) => item.kind === 'ID' && item.value !== null);
}

/** Categories that have alerts (rank order), plus the selected one so it can be cleared. */
export function categoryChips(
  summary: AlertsSummary,
  selected: AlertCategory | null,
): AlertCategory[] {
  return ALERT_CATEGORIES.filter(
    (category) => summary.by_category[category] > 0 || category === selected,
  );
}

export function severityCount(summary: AlertsSummary, severity: AlertSeverity): number {
  if (severity === 'CRITICAL') {
    return summary.critical_count;
  }
  return severity === 'WARNING' ? summary.warning_count : summary.info_count;
}
