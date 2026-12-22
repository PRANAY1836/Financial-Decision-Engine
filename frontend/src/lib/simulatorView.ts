/**
 * Display helpers for the Simulator tab (Milestone 8).
 *
 * As in stsView, `comparisonRows` converts amounts with `Number()` only to place chart
 * points; every label, tooltip and table cell formats the API's exact decimal strings.
 * No financial arithmetic happens on the client.
 */
import type {
  DelayedPurchase,
  EmiMode,
  InstallmentWindow,
  SimulatedPoint,
  SimulationOutcome,
  SimulationResponse,
  SimulationStatus,
} from './apiClient.ts';
import { formatDay } from './stsView.ts';

export const EMI_MODE_LABELS: Record<EmiMode, string> = {
  REDUCING_BALANCE: 'Reducing balance',
  FLAT_RATE: 'Flat rate',
  NO_COST_EMI: 'No-cost EMI',
};

/** Status always shows an icon and a label, never colour alone. */
export const STATUS_DISPLAY: Record<
  SimulationStatus,
  { icon: string; label: string; className: string; explanation: string }
> = {
  SAFE: {
    icon: '✓',
    label: 'Safe',
    className: 'bg-emerald-500/20 text-emerald-300 ring-emerald-500/30',
    explanation: 'Stays above your safety buffer through the horizon.',
  },
  CLIFF_WARNING: {
    icon: '⚠',
    label: 'Horizon cliff',
    className: 'bg-amber-500/20 text-amber-200 ring-amber-500/30',
    explanation:
      'Safe within the horizon, but a drop in the 7 days after it goes below your buffer.',
  },
  BREACHES_BUFFER: {
    icon: '⚠',
    label: 'Below your buffer',
    className: 'bg-orange-500/20 text-orange-200 ring-orange-500/30',
    explanation: 'Your unencumbered cash would dip below your safety buffer.',
  },
  SHORTFALL: {
    icon: '⛔',
    label: 'Shortfall',
    className: 'bg-rose-500/20 text-rose-300 ring-rose-500/30',
    explanation: 'Your liquid cash would go below ₹0.',
  },
};

export const WINDOW_LABELS: Record<InstallmentWindow, string> = {
  HORIZON: 'In horizon',
  LOOKAHEAD: 'Lookahead',
  BEYOND: 'Beyond horizon',
};

export type PlanKey = 'cash_now' | 'delayed' | 'emi';

export interface PlanOption {
  key: PlanKey;
  label: string;
  /** The label inside a sentence ("the EMI plan"): acronyms keep their case. */
  phrase: string;
  /** null: the plan is not available (no safe delayed date, or no EMI terms). */
  outcome: SimulationOutcome | null;
}

export function planOptions(simulation: SimulationResponse): PlanOption[] {
  return [
    { key: 'cash_now', label: 'Cash now', phrase: 'cash now', outcome: simulation.cash_now },
    {
      key: 'delayed',
      label: 'Delayed',
      phrase: 'delayed purchase',
      outcome: simulation.delayed_purchase.impact,
    },
    { key: 'emi', label: 'EMI', phrase: 'EMI', outcome: simulation.emi?.liquidity ?? null },
  ];
}

export interface ComparisonRow {
  date: string;
  baseline: number;
  simulated: number;
  baselineInr: string;
  simulatedInr: string;
  lookahead: boolean;
}

function windowPoints(outcome: SimulationOutcome): [SimulatedPoint, boolean][] {
  return [
    ...outcome.daily_curve.map((point): [SimulatedPoint, boolean] => [point, false]),
    ...outcome.lookahead_curve.map((point): [SimulatedPoint, boolean] => [point, true]),
  ];
}

/** Unencumbered troughs without and with the plan, day by day (horizon, then lookahead). */
export function comparisonRows(
  baseline: SimulationOutcome,
  plan: SimulationOutcome,
): ComparisonRow[] {
  const planByDate = new Map(windowPoints(plan).map(([point]) => [point.date, point]));
  return windowPoints(baseline).flatMap(([point, lookahead]) => {
    const planned = planByDate.get(point.date);
    if (!planned) {
      return [];
    }
    return [
      {
        date: point.date,
        baseline: Number(point.trough_unencumbered_inr),
        simulated: Number(planned.trough_unencumbered_inr),
        baselineInr: point.trough_unencumbered_inr,
        simulatedInr: planned.trough_unencumbered_inr,
        lookahead,
      },
    ];
  });
}

/** The headline of the Delayed Purchase card. */
export function delayedHeadline(delayed: DelayedPurchase): string {
  if (delayed.earliest_safe_date === null || delayed.delay_days === null) {
    return 'Not safe within horizon';
  }
  if (delayed.delay_days === 0) {
    return `Safe on ${formatDay(delayed.earliest_safe_date)}: no need to wait`;
  }
  const days = delayed.delay_days === 1 ? '1 day' : `${String(delayed.delay_days)} days`;
  return `Wait ${days}: buy on ${formatDay(delayed.earliest_safe_date)}`;
}

/** "1 instalment" / "6 instalments". */
export function instalments(count: number): string {
  return count === 1 ? '1 instalment' : `${String(count)} instalments`;
}

/** A pressed / unpressed toggle button (the Overview tab's style). */
export function toggleClass(selected: boolean): string {
  return `rounded-md px-3 py-1 text-sm font-medium ring-1 ring-inset disabled:opacity-50 ${
    selected
      ? 'bg-emerald-500 text-slate-950 ring-emerald-500'
      : 'bg-card text-slate-700 ring-slate-300 hover:bg-white/5'
  }`;
}
