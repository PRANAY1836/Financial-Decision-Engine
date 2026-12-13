/**
 * Display formatting for Indian Rupee amounts (en-IN grouping: 1,25,000.50).
 *
 * Display only: callers pass values that were already computed exactly
 * (financial arithmetic never happens in floating point on the client).
 * API money arrives as decimal strings ("12500.50"); those are formatted
 * from the string itself, so no float conversion can round a paisa away.
 */
const inrFormatter = new Intl.NumberFormat('en-IN', {
  style: 'currency',
  currency: 'INR',
  currencyDisplay: 'symbol',
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

const DECIMAL_STRING = /^-?\d+(?:\.\d+)?$/;

export function formatINR(amount: number | string): string {
  if (typeof amount === 'string') {
    const text = amount.trim();
    if (!DECIMAL_STRING.test(text)) {
      throw new RangeError('formatINR expects a decimal string such as "12500.50"');
    }
    return inrFormatter.format(text as `${number}`);
  }
  if (!Number.isFinite(amount)) {
    throw new RangeError('formatINR expects a finite number');
  }
  return inrFormatter.format(amount);
}
