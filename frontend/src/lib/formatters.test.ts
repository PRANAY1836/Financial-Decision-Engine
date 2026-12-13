import { describe, expect, it } from 'vitest';

import { formatINR } from './formatters.ts';

describe('formatINR', () => {
  it('uses en-IN lakh grouping with two decimals', () => {
    expect(formatINR(125000.5)).toBe('₹1,25,000.50');
  });

  it('formats crores and small values', () => {
    expect(formatINR(12345678.9)).toBe('₹1,23,45,678.90');
    expect(formatINR(0)).toBe('₹0.00');
    expect(formatINR(999.999)).toBe('₹1,000.00');
  });

  it('formats negative amounts', () => {
    expect(formatINR(-1500)).toBe('-₹1,500.00');
  });

  it('rejects non-finite input', () => {
    expect(() => formatINR(Number.NaN)).toThrow(RangeError);
    expect(() => formatINR(Number.POSITIVE_INFINITY)).toThrow(RangeError);
  });
});

describe('formatINR with API decimal strings', () => {
  it('formats strings exactly, beyond float precision', () => {
    expect(formatINR('12500.50')).toBe('₹12,500.50');
    expect(formatINR('999999999999.99')).toBe('₹9,99,99,99,99,999.99');
    expect(formatINR('-2500.75')).toBe('-₹2,500.75');
    expect(formatINR('0.00')).toBe('₹0.00');
  });

  it('rejects strings that are not plain decimals', () => {
    expect(() => formatINR('1e3')).toThrow(RangeError);
    expect(() => formatINR('12,500')).toThrow(RangeError);
    expect(() => formatINR('')).toThrow(RangeError);
  });
});
