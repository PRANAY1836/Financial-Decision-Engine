import { describe, expect, it } from 'vitest';

import {
  buildAllocationCreate,
  buildGoalCreate,
  emptyAllocationForm,
  emptyGoalForm,
  progressWidthPct,
} from './savingsForm.ts';

describe('savings form helpers', () => {
  it('builds a goal with only the fields that were filled in', () => {
    expect(
      buildGoalCreate({
        ...emptyGoalForm(),
        name: '  Car ',
        targetAmountInr: '5,00,000',
      }),
    ).toEqual({
      ok: true,
      body: { name: 'Car', target_amount_inr: '500000.00' },
    });
    expect(
      buildGoalCreate({
        name: 'Trip',
        targetAmountInr: '75000.5',
        targetDate: '2027-05-01',
        dedicatedAccountId: 'acc-1',
        note: ' Goa ',
      }),
    ).toEqual({
      ok: true,
      body: {
        name: 'Trip',
        target_amount_inr: '75000.50',
        target_date: '2027-05-01',
        dedicated_account_id: 'acc-1',
        note: 'Goa',
      },
    });
  });

  it('rejects an empty name, a zero target, a bad date and a long note', () => {
    const result = buildGoalCreate({
      name: ' ',
      targetAmountInr: '0',
      targetDate: '1999-12-31',
      dedicatedAccountId: '',
      note: 'x'.repeat(281),
    });
    expect(result.ok).toBe(false);
    expect(!result.ok && Object.keys(result.errors).sort()).toEqual([
      'name',
      'note',
      'targetAmountInr',
      'targetDate',
    ]);
    const long = buildGoalCreate({
      ...emptyGoalForm(),
      name: 'x'.repeat(121),
      targetAmountInr: '1',
    });
    expect(!long.ok && long.errors.name).toMatch(/120 characters/);
  });

  it('builds allocations and validates them', () => {
    expect(
      buildAllocationCreate({
        ...emptyAllocationForm('2026-12-20'),
        amountInr: '10000',
      }),
    ).toEqual({
      ok: true,
      body: { allocation_date: '2026-12-20', amount_inr: '10000.00' },
    });
    expect(
      buildAllocationCreate({
        allocationDate: '2026-12-20',
        amountInr: '1.5',
        sourceAccountId: 'acc-2',
        note: 'bonus',
      }),
    ).toEqual({
      ok: true,
      body: {
        allocation_date: '2026-12-20',
        amount_inr: '1.50',
        source_account_id: 'acc-2',
        note: 'bonus',
      },
    });
    const bad = buildAllocationCreate({
      ...emptyAllocationForm(''),
      amountInr: '-5',
    });
    expect(!bad.ok && Object.keys(bad.errors).sort()).toEqual(['allocationDate', 'amountInr']);
  });

  it('draws progress from the whole-number part, clamped to 0-100', () => {
    expect(progressWidthPct('25.99')).toBe(25);
    expect(progressWidthPct('116.67')).toBe(100);
    expect(progressWidthPct('0.00')).toBe(0);
    expect(progressWidthPct('junk')).toBe(0);
  });
});
