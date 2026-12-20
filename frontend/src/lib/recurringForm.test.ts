import { describe, expect, it } from 'vitest';

import {
  buildManualSettlement,
  buildRuleCreate,
  emptyManualForm,
  emptyRuleForm,
  type RuleFormValues,
} from './recurringForm.ts';

function rule(overrides: Partial<RuleFormValues> = {}): RuleFormValues {
  return {
    ...emptyRuleForm('2026-03-15', 'acc-1'),
    title: ' Rent ',
    amountInr: '25000',
    ...overrides,
  };
}

describe('recurring rule form', () => {
  it('builds an EXPENSE rule without certainty', () => {
    const built = buildRuleCreate(rule({ anchorDate: '2026-01-31', note: '  flat ' }));
    expect(built).toEqual({
      ok: true,
      body: {
        account_id: 'acc-1',
        title: 'Rent',
        rule_type: 'EXPENSE',
        amount_inr: '25000.00',
        cadence: 'MONTHLY',
        anchor_date: '2026-01-31',
        note: 'flat',
      },
    });
  });

  it('always sends certainty for INCOME rules, plus optional fields', () => {
    const built = buildRuleCreate(
      rule({
        ruleType: 'INCOME',
        certainty: 'ESTIMATED',
        cadence: 'YEARLY',
        categoryId: 'cat-2',
        endDate: '2030-03-15',
      }),
    );
    expect(built.ok && built.body).toMatchObject({
      rule_type: 'INCOME',
      certainty: 'ESTIMATED',
      cadence: 'YEARLY',
      category_id: 'cat-2',
      end_date: '2030-03-15',
    });
  });

  it('reports every invalid field', () => {
    const built = buildRuleCreate(
      rule({
        accountId: '',
        title: '  ',
        amountInr: '0',
        anchorDate: '1999-12-31',
        note: 'x'.repeat(281),
      }),
    );
    expect(built.ok).toBe(false);
    expect(!built.ok && Object.keys(built.errors).sort()).toEqual([
      'accountId',
      'amountInr',
      'anchorDate',
      'note',
      'title',
    ]);
  });

  it('rejects an end date before the first date', () => {
    const built = buildRuleCreate(rule({ anchorDate: '2026-03-15', endDate: '2026-03-14' }));
    expect(!built.ok && built.errors.endDate).toMatch(/cannot be before/);
  });
});

describe('manual settlement form', () => {
  it('starts from today and the expected amount', () => {
    expect(emptyManualForm('2026-03-15', '25000.00')).toEqual({
      settledDate: '2026-03-15',
      amountInr: '25000.00',
      note: '',
    });
  });

  it('builds the request body', () => {
    expect(
      buildManualSettlement({ settledDate: '2026-03-14', amountInr: '24,990', note: ' cash ' }, '2026-03-15'),
    ).toEqual({
      ok: true,
      body: { settled_date: '2026-03-14', settled_amount_inr: '24990.00', settlement_note: 'cash' },
    });
  });

  it('rejects future dates and non-positive amounts', () => {
    const built = buildManualSettlement(
      { settledDate: '2026-03-16', amountInr: '0', note: '' },
      '2026-03-15',
    );
    expect(built.ok).toBe(false);
    expect(!built.ok && built.errors.settledDate).toBe(
      'The settlement date cannot be later than today.',
    );
    expect(!built.ok && built.errors.amountInr).toMatch(/above zero/);
    expect(!built.ok && Object.keys(built.errors).sort()).toEqual(['amountInr', 'settledDate']);
  });
});
