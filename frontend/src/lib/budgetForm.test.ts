import { describe, expect, it } from 'vitest';

import {
  barWidthPct,
  buildBudgetLimit,
  daysInMonth,
  isValidMonth,
  monthOf,
  monthProgressPct,
  paceStatus,
  shiftMonth,
} from './budgetForm.ts';

describe('budget form helpers', () => {
  it('derives and validates YYYY-MM months', () => {
    expect(monthOf('2026-03-15')).toBe('2026-03');
    expect(isValidMonth('2026-03')).toBe(true);
    expect(isValidMonth('2000-01')).toBe(true);
    for (const bad of ['2026-13', '2026-00', '2026-3', '1999-12', '3000-01', '2026-03-01', '']) {
      expect(isValidMonth(bad)).toBe(false);
    }
  });

  it('shifts months across year boundaries', () => {
    expect(shiftMonth('2026-12', 1)).toBe('2027-01');
    expect(shiftMonth('2026-01', -1)).toBe('2025-12');
    expect(shiftMonth('2026-03', 12)).toBe('2027-03');
  });

  it('counts days per month including leap years', () => {
    expect(daysInMonth('2026-02')).toBe(28);
    expect(daysInMonth('2028-02')).toBe(29);
    expect(daysInMonth('2026-12')).toBe(31);
  });

  it('measures month progress in whole percent', () => {
    expect(monthProgressPct('2026-03', '2026-03-15')).toBe(48); // 15/31
    expect(monthProgressPct('2026-03', '2026-03-31')).toBe(100);
    expect(monthProgressPct('2026-03', '2026-02-28')).toBe(0);
    expect(monthProgressPct('2026-03', '2026-04-01')).toBe(100);
  });

  it('draws the bar from the integer part only, clamped to 0–100', () => {
    expect(barWidthPct('25.99')).toBe(25);
    expect(barWidthPct('116.68')).toBe(100);
    expect(barWidthPct('-20.00')).toBe(0);
    expect(barWidthPct('0.00')).toBe(0);
  });

  it('classifies pace against the month', () => {
    expect(paceStatus({ is_over_budget: true, utilization_pct: '116.68' }, 50)).toBe('over');
    expect(paceStatus({ is_over_budget: false, utilization_pct: '60.00' }, 50)).toBe('ahead');
    expect(paceStatus({ is_over_budget: false, utilization_pct: '50.99' }, 50)).toBe('on-track');
  });

  it('accepts positive limits as two-decimal strings', () => {
    expect(buildBudgetLimit(' 12,000 ')).toEqual({ ok: true, limitInr: '12000.00' });
    expect(buildBudgetLimit('99.5')).toEqual({ ok: true, limitInr: '99.50' });
    for (const bad of ['', '0', '-5', '1.234', 'abc']) {
      expect(buildBudgetLimit(bad).ok).toBe(false);
    }
  });
});
