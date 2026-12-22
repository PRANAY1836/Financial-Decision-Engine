/**
 * Pure helpers behind the dashboard visuals (rings, gauges, bars).
 *
 * Amounts arrive as exact decimal strings. Ratios are computed from integer
 * paise (BigInt), never from floating-point rupees, and only the final share
 * is turned into a plain number for drawing.
 */
import type { Transaction } from './apiClient.ts';

const DECIMAL = /^(-?)(\d+)(?:\.(\d+))?$/;

/** "1234.5" -> 123450n. Throws RangeError for anything that is not a decimal string. */
export function toPaise(amount: string): bigint {
  const match = DECIMAL.exec(amount.trim());
  if (!match) {
    throw new RangeError('toPaise expects a decimal string such as "12500.50"');
  }
  const [, sign, whole, fraction = ''] = match;
  const paise = BigInt(`${whole ?? '0'}${fraction.padEnd(2, '0').slice(0, 2)}`);
  return sign === '-' ? -paise : paise;
}

/** part / whole as a percentage with two decimals (e.g. 83.33), or null when whole <= 0. */
export function percentOf(part: string, whole: string): number | null {
  const denominator = toPaise(whole);
  if (denominator <= 0n) {
    return null;
  }
  return Number((toPaise(part) * 10000n) / denominator) / 100;
}

export function clampPercent(percent: number): number {
  if (!Number.isFinite(percent)) {
    return 0;
  }
  return Math.min(100, Math.max(0, percent));
}

export type Tone = 'good' | 'warn' | 'over';

/** Copilot-style utilisation colours: below 75 % good, 75-99.99 % caution, 100 %+ overrun. */
export function utilizationTone(percent: number): Tone {
  if (percent >= 100) {
    return 'over';
  }
  return percent >= 75 ? 'warn' : 'good';
}

export const TONE_BAR_CLASS: Record<Tone, string> = {
  good: 'bg-emerald-500',
  warn: 'bg-amber-500',
  over: 'bg-rose-500',
};
export const TONE_TEXT_CLASS: Record<Tone, string> = {
  good: 'text-emerald-400',
  warn: 'text-amber-300',
  over: 'text-rose-400',
};
export const TONE_STROKE_CLASS: Record<Tone, string> = {
  good: 'stroke-emerald-500',
  warn: 'stroke-amber-500',
  over: 'stroke-rose-500',
};

/** Stroke geometry for a circular progress ring of the given radius. */
export function ringGeometry(percent: number, radius: number): { circumference: number; offset: number } {
  const circumference = 2 * Math.PI * radius;
  return { circumference, offset: circumference * (1 - clampPercent(percent) / 100) };
}

/**
 * Safe-to-Spend as a share of liquid cash for the hero gauge: 0 when there is
 * nothing to spend or no cash, and never above 100.
 */
export function gaugePercent(safeToSpend: string, liquid: string): number {
  if (toPaise(safeToSpend) <= 0n) {
    return 0;
  }
  const share = percentOf(safeToSpend, liquid);
  return share === null ? 0 : clampPercent(share);
}

export interface SpendSlice {
  key: string;
  label: string;
  amount: string;
  /** Share of the total shown, 0-100. */
  share: number;
}

function paiseToString(paise: bigint): string {
  const negative = paise < 0n;
  const absolute = negative ? -paise : paise;
  const whole = absolute / 100n;
  const cents = (absolute % 100n).toString().padStart(2, '0');
  return `${negative ? '-' : ''}${whole.toString()}.${cents}`;
}

/**
 * Month-to-date spend per category from transactions: posted and pending
 * expenses count, refunds subtract, voided and transfer legs are ignored.
 * Largest first; categories beyond `limit - 1` fold into "Other".
 */
export function spendByCategory(
  transactions: readonly Transaction[],
  categoryNames: ReadonlyMap<string, string>,
  monthPrefix: string,
  limit = 6,
): SpendSlice[] {
  const totals = new Map<string, bigint>();
  for (const txn of transactions) {
    if (txn.status === 'VOIDED' || !txn.txn_date.startsWith(monthPrefix)) {
      continue;
    }
    if (txn.txn_type !== 'EXPENSE' && txn.txn_type !== 'REFUND') {
      continue;
    }
    const key = txn.category_id ?? 'uncategorised';
    const signed = toPaise(txn.amount_inr) * (txn.txn_type === 'EXPENSE' ? 1n : -1n);
    totals.set(key, (totals.get(key) ?? 0n) + signed);
  }
  const rows = [...totals.entries()]
    .filter(([, paise]) => paise > 0n)
    .sort((a, b) => (a[1] === b[1] ? 0 : a[1] > b[1] ? -1 : 1))
    .map(([key, paise]) => ({
      key,
      label: categoryNames.get(key) ?? 'Uncategorised',
      paise,
    }));
  const kept = rows.length > limit ? rows.slice(0, limit - 1) : rows;
  const rest = rows.length > limit ? rows.slice(limit - 1) : [];
  if (rest.length > 0) {
    kept.push({
      key: 'other',
      label: 'Other',
      paise: rest.reduce((sum, row) => sum + row.paise, 0n),
    });
  }
  const total = kept.reduce((sum, row) => sum + row.paise, 0n);
  return kept.map((row) => ({
    key: row.key,
    label: row.label,
    amount: paiseToString(row.paise),
    share: total > 0n ? Number((row.paise * 10000n) / total) / 100 : 0,
  }));
}

/** Signed difference after - before as a decimal string ("-5000.00"). */
export function deltaAmount(before: string, after: string): string {
  return paiseToString(toPaise(after) - toPaise(before));
}

/** The first `YYYY-MM` of a `YYYY-MM-DD` date. */
export function monthOf(date: string): string {
  return date.slice(0, 7);
}

/** Exact sum of decimal strings, as a decimal string. */
export function sumAmounts(amounts: readonly string[]): string {
  return paiseToString(amounts.reduce((sum, amount) => sum + toPaise(amount), 0n));
}

/** `YYYY-MM-DD` plus a number of days (calendar arithmetic in UTC, no timezone drift). */
export function addDays(date: string, days: number): string {
  const [year = 0, month = 1, day = 1] = date.split('-').map(Number);
  const moved = new Date(Date.UTC(year, month - 1, day + days));
  return moved.toISOString().slice(0, 10);
}
