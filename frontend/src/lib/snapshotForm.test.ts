import { describe, expect, it } from 'vitest';

import { normalizeInrInput } from './profileForm.ts';
import { buildSnapshotCreate, emptySnapshotForm, localDate, type SnapshotFormValues } from './snapshotForm.ts';

function form(overrides: Partial<SnapshotFormValues> = {}): SnapshotFormValues {
  return {
    balanceInr: '12500.5',
    balanceBasis: 'AVAILABLE',
    boundaryMode: 'END_OF_DAY',
    snapshotDate: '2026-12-12',
    snapshotDateTime: '',
    note: '',
    ...overrides,
  };
}

describe('normalizeInrInput', () => {
  it('only accepts negatives when allowed', () => {
    expect(normalizeInrInput('-250')).toBeNull();
    expect(normalizeInrInput('-250', { allowNegative: true })).toBe('-250.00');
    expect(normalizeInrInput('-0', { allowNegative: true })).toBe('0.00');
    expect(normalizeInrInput('1,25,000.5', { allowNegative: true })).toBe('125000.50');
    expect(normalizeInrInput('1.234', { allowNegative: true })).toBeNull();
  });
});

describe('buildSnapshotCreate', () => {
  it('sends a date only for END_OF_DAY and START_OF_DAY (profile timezone applies)', () => {
    expect(buildSnapshotCreate(form(), 'Asia/Kolkata')).toEqual({
      ok: true,
      body: {
        balance_inr: '12500.50',
        balance_basis: 'AVAILABLE',
        boundary_mode: 'END_OF_DAY',
        snapshot_date: '2026-12-12',
      },
    });
    const start = buildSnapshotCreate(
      form({ boundaryMode: 'START_OF_DAY', balanceBasis: 'LEDGER', note: '  salary day ' }),
      'Asia/Kolkata',
    );
    expect(start).toEqual({
      ok: true,
      body: {
        balance_inr: '12500.50',
        balance_basis: 'LEDGER',
        boundary_mode: 'START_OF_DAY',
        snapshot_date: '2026-12-12',
        note: 'salary day',
      },
    });
  });

  it('sends an exact instant, its local date and the browser timezone for AS_OF_TIMESTAMP', () => {
    const result = buildSnapshotCreate(
      form({ boundaryMode: 'AS_OF_TIMESTAMP', snapshotDateTime: '2026-12-12T09:15' }),
      'Asia/Kolkata',
    );
    expect(result).toEqual({
      ok: true,
      body: {
        balance_inr: '12500.50',
        balance_basis: 'AVAILABLE',
        boundary_mode: 'AS_OF_TIMESTAMP',
        snapshot_date: '2026-12-12',
        snapshot_time_at: new Date('2026-12-12T09:15').toISOString(),
        snapshot_timezone: 'Asia/Kolkata',
      },
    });
  });

  it('reports field errors instead of sending bad values', () => {
    const result = buildSnapshotCreate(
      form({ balanceInr: '12.345', boundaryMode: 'AS_OF_TIMESTAMP', snapshotDateTime: '' }),
      'UTC',
    );
    expect(result.ok).toBe(false);
    if (!result.ok) {
      expect(Object.keys(result.errors).sort()).toEqual(['balanceInr', 'snapshotDateTime']);
    }
    const noDate = buildSnapshotCreate(form({ snapshotDate: '' }), 'UTC');
    expect(noDate.ok).toBe(false);
    const longNote = buildSnapshotCreate(form({ note: 'x'.repeat(281) }), 'UTC');
    expect(longNote.ok).toBe(false);
  });

  it('defaults to END_OF_DAY on today in the given timezone', () => {
    const now = new Date('2026-12-13T20:00:00Z'); // already 14 Dec in Kolkata
    expect(localDate('Asia/Kolkata', now)).toBe('2026-12-14');
    expect(localDate('UTC', now)).toBe('2026-12-13');
    expect(emptySnapshotForm('Asia/Kolkata', now)).toMatchObject({
      boundaryMode: 'END_OF_DAY',
      balanceBasis: 'AVAILABLE',
      snapshotDate: '2026-12-14',
    });
  });
});
