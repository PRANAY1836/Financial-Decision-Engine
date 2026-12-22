import { describe, expect, it } from 'vitest';

import { transaction } from '../test/fixtures.ts';
import {
  addDays,
  clampPercent,
  deltaAmount,
  gaugePercent,
  monthOf,
  percentOf,
  ringGeometry,
  spendByCategory,
  sumAmounts,
  toPaise,
  utilizationTone,
} from './uiMath.ts';

describe('toPaise', () => {
  it('parses decimal strings exactly, including negatives and short fractions', () => {
    expect(toPaise('1234.50')).toBe(123450n);
    expect(toPaise('7')).toBe(700n);
    expect(toPaise('0.5')).toBe(50n);
    expect(toPaise('-20.05')).toBe(-2005n);
    expect(toPaise('100000000000000.01')).toBe(10000000000000001n);
  });
  it('rejects anything that is not a decimal string', () => {
    expect(() => toPaise('12,500')).toThrow(RangeError);
    expect(() => toPaise('')).toThrow(RangeError);
    expect(() => toPaise('1e3')).toThrow(RangeError);
  });
});

describe('percentOf and gaugePercent', () => {
  it('computes two-decimal percentages from integer paise', () => {
    expect(percentOf('2500.00', '12000.00')).toBe(20.83);
    expect(percentOf('12000.00', '12000.00')).toBe(100);
    expect(percentOf('13000.00', '12000.00')).toBe(108.33);
    expect(percentOf('0.01', '3.00')).toBe(0.33);
  });
  it('returns null when the whole is not positive', () => {
    expect(percentOf('10.00', '0.00')).toBeNull();
    expect(percentOf('10.00', '-5.00')).toBeNull();
  });
  it('shows Safe-to-Spend as a capped share of liquid cash', () => {
    expect(gaugePercent('22400.00', '48400.00')).toBe(46.28);
    expect(gaugePercent('0.00', '48400.00')).toBe(0);
    expect(gaugePercent('-500.00', '48400.00')).toBe(0);
    expect(gaugePercent('5000.00', '0.00')).toBe(0);
    expect(gaugePercent('60000.00', '48400.00')).toBe(100);
  });
});

describe('utilizationTone', () => {
  it('is emerald below 75, amber from 75 to 99.99, rose from 100', () => {
    expect(utilizationTone(0)).toBe('good');
    expect(utilizationTone(74.99)).toBe('good');
    expect(utilizationTone(75)).toBe('warn');
    expect(utilizationTone(99.99)).toBe('warn');
    expect(utilizationTone(100)).toBe('over');
    expect(utilizationTone(250)).toBe('over');
  });
});

describe('rings', () => {
  it('clamps percentages to 0-100', () => {
    expect(clampPercent(-4)).toBe(0);
    expect(clampPercent(140)).toBe(100);
    expect(clampPercent(Number.NaN)).toBe(0);
  });
  it('offsets the ring stroke by the unfilled share', () => {
    const { circumference, offset } = ringGeometry(25, 30);
    expect(circumference).toBeCloseTo(2 * Math.PI * 30);
    expect(offset).toBeCloseTo(circumference * 0.75);
    expect(ringGeometry(100, 30).offset).toBe(0);
    expect(ringGeometry(180, 30).offset).toBe(0);
  });
});

describe('spendByCategory', () => {
  const names = new Map([
    ['food', 'Food'],
    ['rent', 'Rent'],
  ]);
  const base = { txn_date: '2026-12-10', status: 'POSTED' as const };

  it('sums expenses per category, subtracts refunds, skips voided and other months', () => {
    const slices = spendByCategory(
      [
        transaction({ ...base, id: '1', category_id: 'food', amount_inr: '400.50' }),
        transaction({ ...base, id: '2', category_id: 'food', amount_inr: '100.25' }),
        transaction({ ...base, id: '3', category_id: 'food', txn_type: 'REFUND', amount_inr: '50.00' }),
        transaction({ ...base, id: '4', category_id: 'rent', amount_inr: '1000.00' }),
        transaction({ ...base, id: '5', category_id: 'rent', amount_inr: '999.00', status: 'VOIDED' }),
        transaction({ ...base, id: '6', category_id: 'rent', amount_inr: '999.00', txn_date: '2026-11-30' }),
        transaction({ ...base, id: '7', category_id: 'rent', txn_type: 'INCOME', amount_inr: '999.00' }),
      ],
      names,
      '2026-12',
    );
    expect(slices.map((s) => [s.label, s.amount])).toEqual([
      ['Rent', '1000.00'],
      ['Food', '450.75'],
    ]);
    expect(slices[0]?.share).toBeCloseTo(68.93, 1);
    expect(slices[1]?.share).toBeCloseTo(31.07, 1);
  });

  it('labels uncategorised spend and folds the tail into Other', () => {
    const many = ['a', 'b', 'c', 'd'].map((key, index) =>
      transaction({ ...base, id: key, category_id: key, amount_inr: `${String(100 - index)}.00` }),
    );
    const slices = spendByCategory(
      [...many, transaction({ ...base, id: 'u', category_id: null, amount_inr: '1.00' })],
      new Map(),
      '2026-12',
      3,
    );
    expect(slices.map((s) => s.label)).toEqual(['Uncategorised', 'Uncategorised', 'Other']);
    expect(slices.at(-1)?.amount).toBe('196.00');
  });

  it('returns nothing when there is no spend', () => {
    expect(spendByCategory([], names, '2026-12')).toEqual([]);
  });
});

describe('amount helpers', () => {
  it('computes signed deltas exactly', () => {
    expect(deltaAmount('65000.00', '5000.00')).toBe('-60000.00');
    expect(deltaAmount('100.10', '100.20')).toBe('0.10');
    expect(deltaAmount('5.00', '5.00')).toBe('0.00');
    expect(deltaAmount('1.00', '0.99')).toBe('-0.01');
  });
  it('sums decimal strings without floating point drift', () => {
    expect(sumAmounts(['0.10', '0.20', '0.30'])).toBe('0.60');
    expect(sumAmounts([])).toBe('0.00');
  });
  it('adds calendar days across month and year ends', () => {
    expect(addDays('2026-12-15', 30)).toBe('2027-01-14');
    expect(addDays('2028-02-28', 1)).toBe('2028-02-29');
    expect(monthOf('2026-12-15')).toBe('2026-12');
  });
});
