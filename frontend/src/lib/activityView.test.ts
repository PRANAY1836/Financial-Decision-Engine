import { describe, expect, it } from 'vitest';

import { AUDIT_EVENT_TYPES } from './apiClient.ts';
import {
  codeLabel,
  EVENT_FILTER_OPTIONS,
  EVENT_LABELS,
  eventLabel,
  formatLocalTimestamp,
  formatMetadataValue,
  formatUtcTimestamp,
  metadataSummary,
  shortId,
} from './activityView.ts';
import { auditEvent, IMPORT_EVENT, VOID_EVENT } from '../test/fixtures.ts';

describe('activity view helpers', () => {
  it('labels every event type and keeps the server order for the filter', () => {
    expect(EVENT_FILTER_OPTIONS.map((option) => option.value)).toEqual([...AUDIT_EVENT_TYPES]);
    expect(Object.keys(EVENT_LABELS)).toHaveLength(14);
    expect(eventLabel('occurrence.settled_manual')).toBe('Scheduled item settled manually');
    expect(eventLabel('future.event')).toBe('future.event');
  });

  it('formats values from their exact strings', () => {
    expect(formatMetadataValue('amount_inr', '1250.50')).toBe('₹1,250.50');
    expect(formatMetadataValue('txn_date', '2026-03-14')).toBe('14 Mar 2026');
    expect(formatMetadataValue('account_id', 'acc-11112222-3333')).toBe('acc-1111…');
    expect(formatMetadataValue('txn_type', 'EXPENSE')).toBe('Expense');
    expect(formatMetadataValue('total_rows', 6)).toBe('6');
    expect(formatMetadataValue('is_archived', true)).toBe('Yes');
    expect(codeLabel('END_OF_DAY')).toBe('End of day');
    expect(shortId('short')).toBe('short');
  });

  it('summarises a created transaction in a fixed order and drops empty values', () => {
    expect(metadataSummary(auditEvent())).toEqual([
      { key: 'account_id', label: 'Account', value: 'acc-1111…' },
      { key: 'amount_inr', label: 'Amount', value: '₹1,250.50' },
      { key: 'txn_date', label: 'Date', value: '14 Mar 2026' },
      { key: 'txn_type', label: 'Type', value: 'Expense' },
      { key: 'status', label: 'Status', value: 'Posted' },
    ]);
  });

  it('shows status changes and archive transitions as one item', () => {
    expect(metadataSummary(VOID_EVENT)[0]).toEqual({
      key: 'status_change',
      label: 'Status',
      value: 'Voided',
    });
    const settled = auditEvent({
      event_type: 'occurrence.skipped',
      metadata: { status_from: 'PENDING', status_to: 'SKIPPED', expected_amount_inr: '900.00' },
    });
    expect(metadataSummary(settled).map((item) => item.value)).toEqual([
      'Pending → Skipped',
      '₹900.00',
    ]);
    const archived = auditEvent({
      event_type: 'savings_goal.archived',
      metadata: { is_archived_from: false, is_archived_to: true },
    });
    expect(metadataSummary(archived)).toEqual([
      { key: 'archive', label: 'Status', value: 'Archived' },
    ]);
  });

  it('lists import counts', () => {
    const labels = metadataSummary(IMPORT_EVENT).map((item) => `${item.label}: ${item.value}`);
    expect(labels).toEqual([
      'Status: Committed',
      'Account: acc-1111…',
      'Rows: 6',
      'Imported: 4',
      'Duplicates: 1',
      'Errors: 0',
      'Skipped: 1',
    ]);
  });

  it('formats timestamps in UTC and in a given local zone', () => {
    expect(formatUtcTimestamp('2026-03-15T06:00:05.123456Z')).toBe('15 Mar 2026, 06:00:05 UTC');
    const local = formatLocalTimestamp('2026-03-15T06:00:05Z', 'Asia/Kolkata');
    expect(local).toContain('15 Mar 2026');
    expect(local).toContain('11:30');
  });
});
