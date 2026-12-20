import { describe, expect, it } from 'vitest';

import { ALERT_CATEGORIES, ALERT_SEVERITIES, type AlertEvidence } from './apiClient.ts';
import {
  CATEGORY_LABELS,
  categoryChips,
  evidenceLabel,
  formatEvidenceValue,
  formatMonth,
  referenceEvidence,
  SEVERITY_ICONS,
  SEVERITY_LABELS,
  severityCount,
  visibleEvidence,
} from './alertsView.ts';
import { alertsResponse, BUDGET_ALERT, OVERDUE_INCOME_ALERT } from '../test/fixtures.ts';

function item(kind: AlertEvidence['kind'], value: AlertEvidence['value']): AlertEvidence {
  return { key: 'k', kind, value };
}

describe('alerts view helpers', () => {
  it('labels every severity and category', () => {
    for (const severity of ALERT_SEVERITIES) {
      expect(SEVERITY_LABELS[severity]).toBeTruthy();
      expect(SEVERITY_ICONS[severity]).toBeTruthy();
    }
    expect(ALERT_CATEGORIES.map((c) => CATEGORY_LABELS[c])).toEqual([
      'Cash shortfall',
      'Below safety buffer',
      'Horizon cliff',
      'Account shortfall',
      'Same-day dip',
      'Stale balance',
      'Overdue bill',
      'Overdue income',
      'Possible double count',
      'Budget pace',
    ]);
  });

  it.each([
    [item('INR', '-125000.50'), '-₹1,25,000.50'],
    [item('INR', '0.00'), '₹0.00'],
    [item('PERCENT', '82.50'), '82.50%'],
    [item('DATE', '2026-03-17'), '17 Mar 2026'],
    [item('MONTH', '2026-03'), 'March 2026'],
    [item('INT', 42), '42'],
    [item('BOOL', true), 'Yes'],
    [item('BOOL', false), 'No'],
    [item('TEXT', 'Insurance'), 'Insurance'],
    [item('TEXT', 'AMBIGUOUS_SAME_DAY_TXN'), 'Untimed transaction on a snapshot day'],
    [item('TEXT', 'CRITICAL'), 'Critical (30+ days)'],
    [item('INT', null), '—'],
  ])('formats %o exactly as %s', (evidence, text) => {
    expect(formatEvidenceValue(evidence)).toBe(text);
  });

  it('formats a month without shifting it across a timezone', () => {
    expect(formatMonth('2026-12')).toBe('December 2026');
    expect(formatMonth('2027-01')).toBe('January 2027');
  });

  it('labels known keys, ranked drivers and unknown keys', () => {
    expect(evidenceLabel('min_liquid_balance_inr')).toBe('Lowest liquid cash');
    expect(evidenceLabel('spent_pct')).toBe('Used');
    expect(evidenceLabel('binding_driver_2_title')).toBe('Top outflow 2');
    expect(evidenceLabel('binding_driver_2_amount_inr')).toBe('Top outflow 2 amount');
    expect(evidenceLabel('some_new_fact_inr')).toBe('Some new fact');
  });

  it('keeps ids out of the card and offers them as references', () => {
    expect(visibleEvidence(BUDGET_ALERT).map((e) => e.key)).not.toContain('budget_id');
    expect(visibleEvidence(BUDGET_ALERT)).toHaveLength(9);
    expect(referenceEvidence(BUDGET_ALERT).map((e) => e.key)).toEqual(['budget_id', 'category_id']);
    expect(referenceEvidence(OVERDUE_INCOME_ALERT)).toHaveLength(2);
  });

  it('offers category chips only for categories with alerts, keeping the selected one', () => {
    const summary = alertsResponse().summary;
    expect(categoryChips(summary, null)).toEqual(['SHORTFALL', 'OVERDUE_INCOME', 'BUDGET_PACE']);
    expect(categoryChips(summary, 'STALE_SNAPSHOT')).toEqual([
      'SHORTFALL',
      'STALE_SNAPSHOT',
      'OVERDUE_INCOME',
      'BUDGET_PACE',
    ]);
  });

  it('reads the count of each severity from the summary', () => {
    const summary = { ...alertsResponse().summary, critical_count: 4, warning_count: 2 };
    expect(ALERT_SEVERITIES.map((s) => severityCount(summary, s))).toEqual([4, 2, 1]);
  });
});
