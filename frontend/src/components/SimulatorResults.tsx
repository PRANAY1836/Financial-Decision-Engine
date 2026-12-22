import { useState, type ReactNode } from 'react';

import type {
  EmiEvaluation,
  SimulationOutcome,
  SimulationResponse,
  SimulationStatus,
} from '../lib/apiClient.ts';
import { formatINR } from '../lib/formatters.ts';
import {
  delayedHeadline,
  EMI_MODE_LABELS,
  instalments,
  planOptions,
  STATUS_DISPLAY,
  toggleClass,
  WINDOW_LABELS,
  type PlanKey,
} from '../lib/simulatorView.ts';
import { formatDay } from '../lib/stsView.ts';
import { deltaAmount, toPaise } from '../lib/uiMath.ts';
import { SimulatorChart } from './SimulatorChart.tsx';

function StatusBadge({ status }: { status: SimulationStatus }) {
  const display = STATUS_DISPLAY[status];
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${display.className}`}
    >
      <span aria-hidden="true">{display.icon}</span>
      {display.label}
    </span>
  );
}

function Verdict({ status }: { status: SimulationStatus }) {
  return (
    <div className="mt-2">
      <StatusBadge status={status} />
      <p className="mt-1 text-xs text-slate-600">{STATUS_DISPLAY[status].explanation}</p>
    </div>
  );
}

/** `hint` explains the label (shown under it); `note` qualifies the value (a date). */
function Metric({
  label,
  value,
  hint,
  note,
}: {
  label: string;
  value: string;
  hint?: string;
  note?: string;
}) {
  return (
    <div className="flex justify-between gap-3 py-1">
      <dt className="text-slate-600">
        {label}
        {hint ? <span className="block text-xs text-slate-500">{hint}</span> : null}
      </dt>
      <dd className="text-right font-medium whitespace-nowrap tabular-nums">
        {formatINR(value)}
        {note ? <span className="block text-xs font-normal text-slate-500">{note}</span> : null}
      </dd>
    </div>
  );
}

function OutcomeMetrics({ outcome, stsAfter }: { outcome: SimulationOutcome; stsAfter: string }) {
  return (
    <dl className="mt-3 divide-y divide-slate-100 text-sm">
      <Metric label="Safe-to-Spend after" value={stsAfter} />
      <Metric
        label="Lowest unencumbered"
        value={outcome.min_unencumbered_balance_inr}
        note={formatDay(outcome.binding_trough_date)}
      />
      <Metric
        label="Lowest liquid"
        value={outcome.min_liquid_balance_inr}
        note={formatDay(outcome.min_liquid_balance_date)}
      />
    </dl>
  );
}

function Card({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  return (
    <section
      aria-labelledby={id}
      className="rounded-xl border border-line bg-card p-4 shadow-sm"
    >
      <h4 id={id} className="font-medium text-slate-900">
        {title}
      </h4>
      {children}
    </section>
  );
}

function CashNowCard({ simulation }: { simulation: SimulationResponse }) {
  const impact = simulation.cash_now;
  return (
    <Card id="sim-cash-now" title="Cash now">
      <p className="mt-1 text-xs text-slate-500">
        Pay {formatINR(simulation.purchase_amount_inr)} on {formatDay(impact.purchase_date)}.
      </p>
      <Verdict status={impact.status} />
      <OutcomeMetrics outcome={impact} stsAfter={impact.post_purchase_sts_inr} />
    </Card>
  );
}

function DelayedCard({ simulation }: { simulation: SimulationResponse }) {
  const delayed = simulation.delayed_purchase;
  return (
    <Card id="sim-delayed" title="Delayed purchase">
      <p className="mt-1 text-xs text-slate-500">
        The earliest day from {formatDay(delayed.requested_date)} that keeps you safe.
      </p>
      <p className="mt-2 font-medium text-slate-900" data-testid="delayed-headline">
        {delayedHeadline(delayed)}
      </p>
      {delayed.impact ? (
        <>
          <Verdict status={delayed.impact.status} />
          <OutcomeMetrics
            outcome={delayed.impact}
            stsAfter={delayed.impact.post_purchase_sts_inr}
          />
        </>
      ) : (
        <p className="mt-1 text-xs text-slate-600">
          No day up to {formatDay(simulation.horizon_end_date)} keeps your cash above your safety
          buffer. Try a lower price, a longer horizon or an EMI.
        </p>
      )}
    </Card>
  );
}

function EmiCard({ simulation }: { simulation: SimulationResponse }) {
  const emi = simulation.emi;
  if (!emi) {
    return (
      <Card id="sim-emi" title="EMI">
        <p className="mt-2 text-sm text-slate-600">
          Tick “Compare with an EMI” and enter the loan terms to see paying in instalments.
        </p>
      </Card>
    );
  }
  const liquidity = emi.liquidity;
  return (
    <Card id="sim-emi" title="EMI">
      <p className="mt-1 text-xs text-slate-500">
        {EMI_MODE_LABELS[emi.terms.mode]} · {instalments(emi.loan.installment_count)} of{' '}
        {formatINR(emi.loan.monthly_installment_inr)} · {emi.terms.annual_interest_rate_pct}% a
        year
      </p>
      <Verdict status={liquidity.status} />
      <h5 className="mt-3 text-xs font-medium text-slate-700">
        Liquidity impact to {formatDay(simulation.lookahead_end_date)}
      </h5>
      <dl className="mt-1 divide-y divide-slate-100 text-sm">
        <Metric
          label="Paid at purchase"
          value={liquidity.upfront_outflow_inr}
          hint="Down payment and processing fee"
        />
        <Metric label="Safe-to-Spend after" value={liquidity.post_emi_sts_inr} />
        <Metric
          label="Lowest unencumbered"
          value={liquidity.min_unencumbered_balance_inr}
          note={formatDay(liquidity.binding_trough_date)}
        />
      </dl>
      <p className="mt-2 text-xs text-slate-600">
        Counted here: {instalments(liquidity.installments_in_horizon_count)} in your horizon
        and {instalments(liquidity.installments_in_lookahead_count)} in the 7-day lookahead.
      </p>
      {liquidity.installments_beyond_window_count > 0 ? (
        <p
          className="mt-2 rounded-md bg-slate-100 px-2 py-1 text-xs font-medium text-slate-700 ring-1 ring-slate-300 ring-inset"
          data-testid="emi-beyond-window"
        >
          {instalments(liquidity.installments_beyond_window_count)} beyond your planning horizon
          (see the loan cost below)
        </p>
      ) : null}
    </Card>
  );
}

function EmiLoanDetails({ emi }: { emi: EmiEvaluation }) {
  const loan = emi.loan;
  const gst = emi.terms.apply_gst_on_interest;
  return (
    <section aria-labelledby="sim-loan-heading" className="space-y-3">
      <div>
        <h3 id="sim-loan-heading" className="font-medium text-slate-900">
          EMI loan cost (full tenure)
        </h3>
        <p className="text-xs text-slate-500">
          The whole loan from {formatDay(loan.first_due_date)} to {formatDay(loan.last_due_date)},
          including instalments beyond your planning horizon.
        </p>
      </div>
      <dl className="grid grid-cols-1 gap-x-8 text-sm sm:grid-cols-2">
        <Metric label="Financed principal" value={loan.financed_principal_inr} />
        {emi.terms.mode === 'NO_COST_EMI' ? (
          <Metric
            label="No-cost discount"
            value={loan.subvention_discount_inr}
            hint="The seller's discount that pays the interest"
          />
        ) : null}
        <Metric label="Monthly instalment" value={loan.monthly_installment_inr} />
        <Metric label="Total interest" value={loan.total_interest_inr} />
        {gst ? <Metric label="GST on interest (18%)" value={loan.total_gst_inr} /> : null}
        <Metric
          label="Total you pay"
          value={loan.total_outlay_inr}
          hint="Down payment, fee, instalments and GST"
        />
        <Metric label="Extra cost over paying cash" value={loan.extra_cost_over_cash_inr} />
      </dl>
      <div className="max-h-80 overflow-auto">
        <table className="w-full text-left text-xs">
          <caption className="sr-only">EMI amortisation schedule</caption>
          <thead className="text-slate-500">
            <tr>
              <th className="py-1 pr-3 font-medium">#</th>
              <th className="py-1 pr-3 font-medium">Due</th>
              <th className="py-1 pr-3 text-right font-medium">Instalment</th>
              <th className="py-1 pr-3 text-right font-medium">Principal</th>
              <th className="py-1 pr-3 text-right font-medium">Interest</th>
              {gst ? <th className="py-1 pr-3 text-right font-medium">GST</th> : null}
              {gst ? <th className="py-1 pr-3 text-right font-medium">Total paid</th> : null}
              <th className="py-1 pr-3 text-right font-medium">Balance after</th>
              <th className="py-1 font-medium">Window</th>
            </tr>
          </thead>
          <tbody>
            {loan.schedule.map((row) => (
              <tr key={row.number} className="border-t border-slate-100">
                <td className="py-1 pr-3 tabular-nums">{String(row.number)}</td>
                <td className="py-1 pr-3 whitespace-nowrap">{formatDay(row.due_date)}</td>
                <td className="py-1 pr-3 text-right tabular-nums">
                  {formatINR(row.installment_inr)}
                </td>
                <td className="py-1 pr-3 text-right tabular-nums">{formatINR(row.principal_inr)}</td>
                <td className="py-1 pr-3 text-right tabular-nums">{formatINR(row.interest_inr)}</td>
                {gst ? (
                  <td className="py-1 pr-3 text-right tabular-nums">{formatINR(row.gst_inr)}</td>
                ) : null}
                {gst ? (
                  <td className="py-1 pr-3 text-right tabular-nums">
                    {formatINR(row.total_payment_inr)}
                  </td>
                ) : null}
                <td className="py-1 pr-3 text-right tabular-nums">
                  {formatINR(row.closing_principal_inr)}
                </td>
                <td className="py-1 whitespace-nowrap">
                  {row.window === 'BEYOND' ? (
                    <span className="inline-flex rounded-full bg-slate-100 px-2 py-0.5 font-medium text-slate-700 ring-1 ring-slate-300 ring-inset">
                      {WINDOW_LABELS.BEYOND}
                    </span>
                  ) : (
                    <span className="text-slate-500">{WINDOW_LABELS[row.window]}</span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

/** Cash Now vs Delayed vs EMI side by side, the comparison chart and the full EMI loan. */
const VERDICT_CALLOUT: Record<SimulationStatus, { text: string; className: string }> = {
  SAFE: {
    text: 'Looks safe: paying now keeps you above your safety buffer.',
    className: 'border-emerald-500/30 bg-emerald-500/10 text-emerald-200',
  },
  CLIFF_WARNING: {
    text: 'Proceed with care: safe within the horizon, but a drop just after it goes below your buffer.',
    className: 'border-amber-500/30 bg-amber-500/10 text-amber-200',
  },
  BREACHES_BUFFER: {
    text: 'Not advised: paying now takes your cash below your safety buffer.',
    className: 'border-orange-500/30 bg-orange-500/10 text-orange-200',
  },
  SHORTFALL: {
    text: 'Do not pay now: it would overdraw your liquid cash.',
    className: 'border-rose-500/30 bg-rose-500/10 text-rose-200',
  },
};

const AFTER_BAR: Record<SimulationStatus, string> = {
  SAFE: 'bg-emerald-500',
  CLIFF_WARNING: 'bg-amber-500',
  BREACHES_BUFFER: 'bg-orange-500',
  SHORTFALL: 'bg-rose-500',
};

/** Safe-to-Spend before and after paying now, with the change and a plain verdict. */
export function ImpactComparison({ simulation }: { simulation: SimulationResponse }) {
  const before = simulation.baseline.safe_to_spend_inr;
  const after = simulation.cash_now.post_purchase_sts_inr;
  const delta = deltaAmount(before, after);
  const deltaPaise = toPaise(delta);
  const beforePaise = toPaise(before);
  const afterPaise = toPaise(after);
  const scale = [beforePaise, afterPaise, 1n].reduce((a, b) => (a > b ? a : b));
  const width = (paise: bigint) =>
    paise <= 0n ? 0 : Math.max(2, Number((paise * 10000n) / scale) / 100);
  const status = simulation.cash_now.status;
  const callout = VERDICT_CALLOUT[status];
  const deltaClass =
    deltaPaise < 0n
      ? 'bg-rose-500/15 text-rose-300 ring-rose-500/30'
      : deltaPaise > 0n
        ? 'bg-emerald-500/15 text-emerald-300 ring-emerald-500/30'
        : 'bg-hover text-slate-600 ring-line';
  return (
    <section
      aria-labelledby="impact-heading"
      data-testid="impact-comparison"
      className="rounded-xl border border-line bg-card shadow-xs p-5"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h4 id="impact-heading" className="text-sm font-semibold text-slate-800">
          Safe-to-Spend: before vs after paying now
        </h4>
        <span
          data-testid="impact-delta"
          className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-sm font-semibold tabular-nums ring-1 ring-inset ${deltaClass}`}
        >
          {deltaPaise > 0n ? '+' : ''}
          {formatINR(delta)}
        </span>
      </div>
      <dl className="mt-4 space-y-3 text-sm">
        <div>
          <div className="mb-1 flex justify-between text-slate-600">
            <dt>Before</dt>
            <dd className="tabular-nums text-slate-900">{formatINR(before)}</dd>
          </div>
          <div
            role="img"
            aria-label="Safe-to-Spend before the purchase"
            className="h-2.5 w-full overflow-hidden rounded-full bg-hover"
          >
            <div
              className="h-full rounded-full bg-emerald-500 transition-[width] duration-500 ease-out"
              style={{ width: `${String(width(beforePaise))}%` }}
            />
          </div>
        </div>
        <div>
          <div className="mb-1 flex justify-between text-slate-600">
            <dt>After</dt>
            <dd className="tabular-nums text-slate-900">{formatINR(after)}</dd>
          </div>
          <div
            role="img"
            aria-label="Safe-to-Spend after the purchase"
            className="h-2.5 w-full overflow-hidden rounded-full bg-hover"
          >
            <div
              className={`h-full rounded-full transition-[width] duration-500 ease-out ${AFTER_BAR[status]}`}
              style={{ width: `${String(width(afterPaise))}%` }}
            />
          </div>
        </div>
      </dl>
      <p
        data-testid="impact-verdict"
        className={`mt-4 rounded-lg border px-3 py-2 text-sm ${callout.className}`}
      >
        {callout.text}
      </p>
    </section>
  );
}

export function SimulationResults({
  simulation,
  title,
}: {
  simulation: SimulationResponse;
  title: string | null;
}) {
  const [planKey, setPlanKey] = useState<PlanKey>('cash_now');
  const options = planOptions(simulation);
  const selected = options.find((option) => option.key === planKey && option.outcome);
  return (
    <section aria-labelledby="sim-results-heading" className="space-y-5">
      <div>
        <h3 id="sim-results-heading" className="text-base font-semibold">
          {title ? `Results: ${title}` : 'Results'}
        </h3>
        <p className="mt-1 text-sm text-slate-600">
          {formatINR(simulation.purchase_amount_inr)} on {formatDay(simulation.target_date)} ·{' '}
          {String(simulation.horizon_days)}-day horizon to{' '}
          {formatDay(simulation.horizon_end_date)} · safety buffer{' '}
          {formatINR(simulation.safety_buffer_inr)}
        </p>
        {simulation.includes_estimated_income ? (
          <span
            className="mt-2 inline-flex items-center rounded-full bg-amber-500/20 px-2 py-0.5 text-xs font-medium text-amber-200 ring-1 ring-amber-500/30 ring-inset"
            data-testid="results-estimated-income"
          >
            ⚠ Includes estimated income — not guaranteed
          </span>
        ) : null}
      </div>
      <ImpactComparison simulation={simulation} />
      <p className="flex flex-wrap items-center gap-2 text-sm" data-testid="baseline-summary">
        Without this purchase your Safe-to-Spend is{' '}
        <strong className="tabular-nums">{formatINR(simulation.baseline.safe_to_spend_inr)}</strong>
        <StatusBadge status={simulation.baseline.status} />
      </p>
      <div className="grid grid-cols-1 gap-4 2xl:grid-cols-3">
        <CashNowCard simulation={simulation} />
        <DelayedCard simulation={simulation} />
        <EmiCard simulation={simulation} />
      </div>
      <div className="space-y-3">
        <div role="group" aria-label="Compare on the chart" className="flex flex-wrap gap-1">
          {options.map((option) => (
            <button
              key={option.key}
              type="button"
              className={toggleClass(selected?.key === option.key)}
              aria-pressed={selected?.key === option.key}
              disabled={!option.outcome}
              onClick={() => {
                setPlanKey(option.key);
              }}
            >
              {option.label}
            </button>
          ))}
        </div>
        {selected?.outcome ? (
          <SimulatorChart
            baseline={simulation.baseline}
            plan={selected.outcome}
            planLabel={selected.label}
            planPhrase={selected.phrase}
            safetyBufferInr={simulation.safety_buffer_inr}
          />
        ) : null}
      </div>
      {simulation.emi ? <EmiLoanDetails emi={simulation.emi} /> : null}
    </section>
  );
}
