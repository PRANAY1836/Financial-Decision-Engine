import { useCallback, useEffect, useState } from 'react';

import {
  fetchSts,
  STS_HORIZON_PRESETS,
  type IncomeCertainty,
  type StsQuery,
  type StsResponse,
} from '../lib/apiClient.ts';
import {
  describeApiError,
  sessionProblem,
  type DescribedError,
  type SessionProblem,
} from '../lib/apiErrors.ts';
import { formatINR } from '../lib/formatters.ts';
import { DRIVER_KIND_LABELS, formatDay, HORIZON_LABELS, warningLines } from '../lib/stsView.ts';
import { FreshnessBadge } from './FreshnessBadge.tsx';
import { InlineError, SessionNotice } from './SessionNotice.tsx';
import { StsCurveChart } from './StsCurveChart.tsx';

type LoadState =
  | { kind: 'loading' }
  | { kind: 'ready'; sts: StsResponse }
  | { kind: 'error'; error: DescribedError };

const CERTAINTY_OPTIONS: { value: IncomeCertainty; label: string }[] = [
  { value: 'CONFIRMED_ONLY', label: 'Confirmed only' },
  { value: 'INCLUDE_ESTIMATED', label: 'Include estimated' },
];

function toggleClass(selected: boolean): string {
  return `rounded-md px-3 py-1 text-sm font-medium ring-1 ring-inset ${
    selected
      ? 'bg-emerald-700 text-white ring-emerald-700'
      : 'bg-white text-slate-700 ring-slate-300 hover:bg-slate-50'
  }`;
}

function ScenarioControls({
  sts,
  disabled,
  onChange,
}: {
  sts: StsResponse | null;
  disabled: boolean;
  onChange: (query: StsQuery) => void;
}) {
  return (
    <div className="flex flex-wrap items-center gap-4">
      <div role="group" aria-label="Horizon" className="flex flex-wrap gap-1">
        {STS_HORIZON_PRESETS.map((days) => (
          <button
            key={days}
            type="button"
            className={toggleClass(sts?.horizon_days === days)}
            aria-pressed={sts?.horizon_days === days}
            disabled={disabled}
            onClick={() => {
              onChange({ horizonDays: days });
            }}
          >
            {HORIZON_LABELS[days]}
          </button>
        ))}
      </div>
      <div role="group" aria-label="Income certainty" className="flex gap-1">
        {CERTAINTY_OPTIONS.map((option) => (
          <button
            key={option.value}
            type="button"
            className={toggleClass(sts?.income_certainty === option.value)}
            aria-pressed={sts?.income_certainty === option.value}
            disabled={disabled}
            onClick={() => {
              onChange({ incomeCertainty: option.value });
            }}
          >
            {option.label}
          </button>
        ))}
      </div>
      {sts?.includes_estimated_income ? (
        <span
          className="inline-flex items-center rounded-full bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-900 ring-1 ring-amber-300 ring-inset"
          data-testid="estimated-income-badge"
        >
          ⚠ Includes estimated income — not guaranteed
        </span>
      ) : null}
    </div>
  );
}

function HeroCard({ sts }: { sts: StsResponse }) {
  return (
    <section
      aria-labelledby="sts-hero-heading"
      className="rounded-lg border border-emerald-200 bg-emerald-50 p-5"
    >
      <h3 id="sts-hero-heading" className="text-sm font-medium text-emerald-900">
        Safe to spend today
      </h3>
      <p className="mt-1 text-4xl font-semibold tracking-tight text-emerald-950 tabular-nums">
        <span data-testid="sts-amount">{formatINR(sts.safe_to_spend_inr)}</span>
      </p>
      <p className="mt-1 text-sm text-emerald-900">
        Keeps at least {formatINR(sts.safety_buffer_inr)} (your safety buffer) through the next{' '}
        {String(sts.horizon_days)} days. Tightest day: {formatDay(sts.binding_trough_date)}.
      </p>
      <dl className="mt-4 grid grid-cols-1 gap-3 text-sm sm:grid-cols-3">
        <div>
          <dt className="text-slate-600">Liquid cash (L) now</dt>
          <dd className="font-medium tabular-nums">{formatINR(sts.current_liquid_balance_inr)}</dd>
        </div>
        <div>
          <dt className="text-slate-600">Unencumbered (U) now</dt>
          <dd className="font-medium tabular-nums">
            {formatINR(sts.current_unencumbered_balance_inr)}
          </dd>
        </div>
        <div>
          <dt className="text-slate-600">Earmarked for savings now</dt>
          <dd className="font-medium tabular-nums">{formatINR(sts.total_earmarked_inr)}</dd>
        </div>
      </dl>
      {sts.binding_drivers.length > 0 ? (
        <div className="mt-4">
          <h4 className="text-sm font-medium text-slate-700">
            What holds it down (on or before {formatDay(sts.binding_trough_date)})
          </h4>
          <ul className="mt-1 divide-y divide-emerald-100 text-sm">
            {sts.binding_drivers.map((driver) => (
              <li key={`${driver.kind}-${driver.source_id}`} className="flex justify-between py-1">
                <span>
                  {driver.title}{' '}
                  <span className="text-xs text-slate-500">
                    {DRIVER_KIND_LABELS[driver.kind]} · {formatDay(driver.date)}
                    {driver.is_overdue ? ' · overdue' : ''}
                  </span>
                </span>
                <span className="tabular-nums">{formatINR(driver.amount_inr)}</span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </section>
  );
}

/** An inline amount that never wraps between its sign and its digits. */
function Amount({ value }: { value: string }) {
  return <span className="whitespace-nowrap">{formatINR(value)}</span>;
}

function CliffBanner({ sts }: { sts: StsResponse }) {
  const cliff = sts.horizon_cliff;
  if (!cliff.triggered || cliff.cliff_date === null) {
    return null;
  }
  return (
    <div role="alert" className="rounded-md border border-amber-300 bg-amber-50 p-4 text-amber-950">
      <p className="font-medium">Horizon cliff on {formatDay(cliff.cliff_date)}</p>
      <p className="mt-1 text-sm">
        Just past your {String(sts.horizon_days)}-day horizon, your unencumbered cash drops to{' '}
        <Amount value={cliff.lookahead_min_unencumbered_inr} />. Spending the full{' '}
        <Amount value={sts.safe_to_spend_inr} /> today would leave{' '}
        <Amount value={cliff.projected_unencumbered_after_sts_inr} /> that day, below your buffer.
      </p>
      <p className="mt-1 text-sm">
        Safe to spend including the next {String(cliff.lookahead_days)} days:{' '}
        <span className="font-semibold" data-testid="cliff-safe-sts">
          {formatINR(cliff.cliff_safe_sts_inr)}
        </span>
      </p>
    </div>
  );
}

function AccountHealth({ sts }: { sts: StsResponse }) {
  if (sts.account_summaries.length === 0) {
    return (
      <p className="text-sm text-slate-600">
        Add an account and record its balance to see your Safe-to-Spend.
      </p>
    );
  }
  return (
    <table className="w-full text-left text-sm">
      <caption className="mb-2 text-left text-sm font-medium text-slate-700">
        Per-account health
      </caption>
      <thead className="text-xs text-slate-500">
        <tr>
          <th className="py-1 pr-3 font-medium">Account</th>
          <th className="py-1 pr-3 text-right font-medium">Balance now</th>
          <th className="py-1 pr-3 font-medium">Freshness</th>
          <th className="py-1 text-right font-medium">Lowest in horizon</th>
        </tr>
      </thead>
      <tbody>
        {sts.account_summaries.map((account) => (
          <tr key={account.account_id} className="border-t border-slate-100">
            <td className="py-2 pr-3">{account.name}</td>
            <td className="py-2 pr-3 text-right tabular-nums">
              {formatINR(account.current_liquid_balance_inr)}
            </td>
            <td className="py-2 pr-3">
              <FreshnessBadge
                status={account.freshness_status}
                ageDays={account.snapshot_age_days}
              />
            </td>
            <td className="py-2 text-right tabular-nums">
              {formatINR(account.min_projected_liquid_balance_inr)}
              <span className="block text-xs text-slate-500">
                {formatDay(account.min_balance_date)}
              </span>
              {account.has_account_shortfall ? (
                <span className="mt-1 inline-flex rounded-full bg-rose-100 px-2 py-0.5 text-xs font-medium text-rose-800 ring-1 ring-rose-300 ring-inset">
                  ⛔ Account shortfall
                </span>
              ) : null}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Warnings({ sts }: { sts: StsResponse }) {
  const lines = warningLines(sts);
  if (lines.length === 0) {
    return null;
  }
  return (
    <section aria-labelledby="sts-warnings-heading" className="text-sm">
      <h3 id="sts-warnings-heading" className="font-medium text-slate-700">
        Things to check
      </h3>
      <ul className="mt-1 list-disc space-y-0.5 pl-5 text-slate-700">
        {lines.map((line) => (
          <li key={line}>{line}</li>
        ))}
      </ul>
    </section>
  );
}

export function OverviewPanel({ accessToken }: { accessToken: string }) {
  const [query, setQuery] = useState<StsQuery>({});
  const [state, setState] = useState<LoadState>({ kind: 'loading' });
  const [problem, setProblem] = useState<SessionProblem>(null);

  const handleSessionProblem = useCallback((caught: unknown): boolean => {
    const found = sessionProblem(caught);
    if (found) {
      setProblem(found);
      return true;
    }
    return false;
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    fetchSts(accessToken, query, controller.signal)
      .then((sts) => {
        setState({ kind: 'ready', sts });
      })
      .catch((caught: unknown) => {
        if (!controller.signal.aborted && !handleSessionProblem(caught)) {
          setState({ kind: 'error', error: describeApiError(caught) });
        }
      });
    return () => {
      controller.abort();
    };
  }, [accessToken, query, handleSessionProblem]);

  if (problem) {
    return <SessionNotice problem={problem} />;
  }

  const sts = state.kind === 'ready' ? state.sts : null;
  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-lg font-semibold">Overview</h2>
        <p className="mt-1 text-sm text-slate-600">
          How much you can spend today without dropping below your safety buffer, from your
          balances, scheduled bills and income, and savings earmarks.
        </p>
      </div>
      <ScenarioControls
        sts={sts}
        disabled={state.kind === 'loading'}
        onChange={(change) => {
          // Keep the other scenario setting; the server echoes what it used.
          setQuery((current) =>
            sts
              ? { horizonDays: sts.horizon_days, incomeCertainty: sts.income_certainty, ...change }
              : { ...current, ...change },
          );
        }}
      />
      {state.kind === 'loading' ? (
        <p className="text-sm text-slate-600">Calculating your Safe-to-Spend…</p>
      ) : null}
      {state.kind === 'error' ? <InlineError error={state.error} /> : null}
      {sts ? (
        <>
          <CliffBanner sts={sts} />
          <HeroCard sts={sts} />
          <StsCurveChart sts={sts} />
          <Warnings sts={sts} />
          <AccountHealth sts={sts} />
        </>
      ) : null}
    </div>
  );
}
