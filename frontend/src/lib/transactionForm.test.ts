import { describe, expect, it } from 'vitest';

import {
  buildTransactionCreate,
  buildTransferCreate,
  categoryKindFor,
  emptyTransactionForm,
  emptyTransferForm,
  positiveAmount,
} from './transactionForm.ts';

describe('positiveAmount', () => {
  it.each([
    ['1250.5', '1250.50'],
    ['1,25,000', '125000.00'],
    [' 0.01 ', '0.01'],
    ['007', '7.00'],
  ])('normalises %s to %s', (raw, expected) => {
    expect(positiveAmount(raw)).toBe(expected);
  });

  it.each(['', '0', '0.00', '-5', '1.005', 'abc', '1e3', '1234567890123'])('rejects %s', (raw) => {
    expect(positiveAmount(raw)).toBeNull();
  });
});

describe('buildTransactionCreate', () => {
  const base = { ...emptyTransactionForm('2026-12-14', 'acc-1'), amountInr: '99.9', merchantOrTitle: ' Tea ' };

  it('builds a minimal body without direction, category or note', () => {
    expect(buildTransactionCreate(base)).toEqual({
      ok: true,
      body: {
        account_id: 'acc-1',
        txn_type: 'EXPENSE',
        amount_inr: '99.90',
        txn_date: '2026-12-14',
        merchant_or_title: 'Tea',
        status: 'POSTED',
      },
    });
  });

  it('includes category, note and status when set', () => {
    const result = buildTransactionCreate({
      ...base,
      txnType: 'REFUND',
      categoryId: 'cat-1',
      note: '  returned ',
      status: 'PENDING',
    });
    expect(result).toMatchObject({
      ok: true,
      body: { txn_type: 'REFUND', category_id: 'cat-1', note: 'returned', status: 'PENDING' },
    });
  });

  it('reports every invalid field', () => {
    const result = buildTransactionCreate({
      ...base,
      accountId: '',
      amountInr: '0',
      txnDate: '1999-12-31',
      merchantOrTitle: '  ',
      note: 'x'.repeat(281),
    });
    expect(result.ok).toBe(false);
    expect(result.ok ? {} : Object.keys(result.errors).sort()).toEqual([
      'accountId',
      'amountInr',
      'merchantOrTitle',
      'note',
      'txnDate',
    ]);
  });
});

describe('buildTransferCreate', () => {
  const base = {
    ...emptyTransferForm('2026-12-14'),
    fromAccountId: 'acc-1',
    toAccountId: 'acc-2',
    amountInr: '5000',
  };

  it('builds a transfer body', () => {
    expect(buildTransferCreate({ ...base, note: ' rent ' })).toEqual({
      ok: true,
      body: {
        from_account_id: 'acc-1',
        to_account_id: 'acc-2',
        amount_inr: '5000.00',
        transfer_date: '2026-12-14',
        note: 'rent',
      },
    });
  });

  it('rejects the same account on both sides', () => {
    const result = buildTransferCreate({ ...base, toAccountId: 'acc-1' });
    expect(result).toEqual({ ok: false, errors: { toAccountId: 'Choose two different accounts.' } });
  });

  it('rejects missing accounts and bad amounts', () => {
    const result = buildTransferCreate({ ...base, fromAccountId: '', toAccountId: '', amountInr: '-1' });
    expect(result.ok ? [] : Object.keys(result.errors).sort()).toEqual([
      'amountInr',
      'fromAccountId',
      'toAccountId',
    ]);
  });
});

describe('categoryKindFor', () => {
  it('maps expenses and refunds to expense categories, income to income', () => {
    expect(categoryKindFor('EXPENSE')).toBe('EXPENSE');
    expect(categoryKindFor('REFUND')).toBe('EXPENSE');
    expect(categoryKindFor('INCOME')).toBe('INCOME');
  });
});
