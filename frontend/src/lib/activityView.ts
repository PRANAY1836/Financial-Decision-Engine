/**
 * Display helpers for the read-only Activity tab (Milestone 10).
 *
 * Audit metadata holds sanitized facts only (ids, dates, two-decimal amounts, counts, flags and
 * status codes). This module picks a label for each one and formats it from its exact string:
 * amounts go through `formatINR`, dates through `formatDay`, and nothing is calculated here.
 */
import { AUDIT_EVENT_TYPES, type AuditEvent, type AuditEventType } from './apiClient.ts';
import { formatINR } from './formatters.ts';
import { formatDay } from './stsView.ts';

export const EVENT_LABELS: Record<AuditEventType, string> = {
  'transaction.created': 'Transaction added',
  'transaction.voided': 'Transaction voided',
  'transfer.created': 'Transfer added',
  'transfer.voided': 'Transfer voided',
  'snapshot.created': 'Balance recorded',
  'csv_import.committed': 'CSV import committed',
  'occurrence.settled_with_txn': 'Scheduled item settled with a transaction',
  'occurrence.settled_manual': 'Scheduled item settled manually',
  'occurrence.skipped': 'Scheduled item skipped',
  'savings_goal.created': 'Savings goal created',
  'savings_goal.archived': 'Savings goal archived',
  'savings_allocation.created': 'Savings allocation added',
  'purchase_scenario.created': 'Purchase scenario saved',
  'purchase_scenario.archived': 'Purchase scenario archived',
};

export const EVENT_FILTER_OPTIONS: { value: AuditEventType; label: string }[] =
  AUDIT_EVENT_TYPES.map((value) => ({ value, label: EVENT_LABELS[value] }));

const isKnownEvent = (value: string): value is AuditEventType =>
  (AUDIT_EVENT_TYPES as readonly string[]).includes(value);

/** A known event's label, or the raw type for one this client does not know yet. */
export function eventLabel(eventType: string): string {
  return isKnownEvent(eventType) ? EVENT_LABELS[eventType] : eventType;
}

const FIELD_LABELS: Record<string, string> = {
  account_id: 'Account',
  from_account_id: 'From account',
  to_account_id: 'To account',
  source_account_id: 'Source account',
  dedicated_account_id: 'Dedicated account',
  category_id: 'Category',
  goal_id: 'Goal',
  transaction_id: 'Transaction',
  amount_inr: 'Amount',
  balance_inr: 'Balance',
  expected_amount_inr: 'Expected',
  settled_amount_inr: 'Settled',
  target_amount_inr: 'Target',
  purchase_amount_inr: 'Purchase',
  txn_date: 'Date',
  transfer_date: 'Date',
  snapshot_date: 'Date',
  settled_date: 'Settled on',
  allocation_date: 'Date',
  target_date: 'Target date',
  txn_type: 'Type',
  boundary_mode: 'Boundary',
  allocation_mode: 'Mode',
  emi_mode: 'EMI',
  status: 'Status',
  horizon_days: 'Horizon (days)',
  total_rows: 'Rows',
  imported_rows: 'Imported',
  duplicate_rows: 'Duplicates',
  error_rows: 'Errors',
  skipped_rows: 'Skipped',
};

/** Shown in this order; anything else follows alphabetically. */
const FIELD_ORDER = Object.keys(FIELD_LABELS);

const AMOUNT = /^-?\d+\.\d{2}$/;
const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

/** "SETTLED_MANUAL" -> "Settled manual". */
export function codeLabel(code: string): string {
  const words = code.toLowerCase().split('_').join(' ');
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** The first block of an id: enough to tell rows apart, never the whole identifier. */
export function shortId(id: string): string {
  return id.length > 8 ? `${id.slice(0, 8)}…` : id;
}

export function fieldLabel(key: string): string {
  return FIELD_LABELS[key] ?? codeLabel(key);
}

export function formatMetadataValue(key: string, value: string | number | boolean): string {
  if (typeof value === 'boolean') {
    return value ? 'Yes' : 'No';
  }
  if (typeof value === 'number') {
    return String(value);
  }
  if (key.endsWith('_inr') && AMOUNT.test(value)) {
    return formatINR(value);
  }
  if (key.endsWith('_date') && ISO_DATE.test(value)) {
    return formatDay(value);
  }
  if (key.endsWith('_id')) {
    return shortId(value);
  }
  return /^[A-Z][A-Z0-9_]*$/.test(value) ? codeLabel(value) : value;
}

export interface MetadataItem {
  key: string;
  label: string;
  value: string;
}

/**
 * The event's facts as labelled, formatted items: a status change reads "Pending → Settled",
 * an archive flag change "Archived", and empty values are left out.
 */
export function metadataSummary(event: AuditEvent): MetadataItem[] {
  const metadata = event.metadata;
  const items: MetadataItem[] = [];
  const from = metadata.status_from;
  const to = metadata.status_to;
  if (typeof to === 'string') {
    const change =
      typeof from === 'string' ? `${codeLabel(from)} → ${codeLabel(to)}` : codeLabel(to);
    items.push({ key: 'status_change', label: 'Status', value: change });
  }
  if (metadata.is_archived_to === true) {
    items.push({ key: 'archive', label: 'Status', value: 'Archived' });
  }
  const handled = new Set(['status_from', 'status_to', 'is_archived_from', 'is_archived_to']);
  const keys = Object.keys(metadata)
    .filter((key) => !handled.has(key))
    .sort((a, b) => {
      const rank = (key: string) => {
        const index = FIELD_ORDER.indexOf(key);
        return index === -1 ? FIELD_ORDER.length : index;
      };
      return rank(a) - rank(b) || a.localeCompare(b);
    });
  for (const key of keys) {
    const value = metadata[key];
    if (value === null || value === undefined) {
      continue;
    }
    items.push({ key, label: fieldLabel(key), value: formatMetadataValue(key, value) });
  }
  return items;
}

const UTC_FORMAT = new Intl.DateTimeFormat('en-GB', {
  timeZone: 'UTC',
  day: 'numeric',
  month: 'short',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hourCycle: 'h23',
});

/** "2026-03-15T06:00:05.123Z" -> "15 Mar 2026, 06:00:05 UTC". */
export function formatUtcTimestamp(iso: string): string {
  return `${UTC_FORMAT.format(new Date(iso))} UTC`;
}

/** The same moment in the viewer's own timezone (or the one given), with its zone name. */
export function formatLocalTimestamp(iso: string, timeZone?: string): string {
  return new Intl.DateTimeFormat('en-GB', {
    ...(timeZone ? { timeZone } : {}),
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
    timeZoneName: 'short',
  }).format(new Date(iso));
}
