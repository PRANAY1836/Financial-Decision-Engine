import { useCallback, useEffect, useState } from 'react';

import {
  ALERT_SEVERITIES,
  fetchAlerts,
  STS_HORIZON_PRESETS,
  type AlertCategory,
  type AlertSeverity,
  type AlertsQuery,
  type AlertsResponse,
  type FinancialAlert,
  type IncomeCertainty,
} from '../lib/apiClient.ts';
import {
  describeApiError,
  sessionProblem,
  type DescribedError,
  type SessionProblem,
} from '../lib/apiErrors.ts';
import {
  CATEGORY_LABELS,
  categoryChips,
  evidenceLabel,
  formatEvidenceValue,
  referenceEvidence,
  SEVERITY_BADGE_CLASSES,
  SEVERITY_CARD_CLASSES,
  SEVERITY_ICONS,
  SEVERITY_LABELS,
  severityCount,
  visibleEvidence,
} from '../lib/alertsView.ts';
import { formatDay, HORIZON_LABELS } from '../lib/stsView.ts';
import { SkeletonCard } from './ui.tsx';
import { InlineError, SessionNotice } from './SessionNotice.tsx';

type LoadState =
  | { kind: 'loading' }
  | { kind: 'ready'; alerts: AlertsResponse }
  | { kind: 'error'; error: DescribedError };

const CERTAINTY_OPTIONS: { value: IncomeCertainty; label: string }[] = [
  { value: 'CONFIRMED_ONLY', label: 'Confirmed only' },
  { value: 'INCLUDE_ESTIMATED', label: 'Include estimated' },
];

function toggleClass(selected: boolean): string {
  return `rounded-md px-3 py-1 text-sm font-medium ring-1 ring-inset ${
    selected
      ? 'bg-emerald-500 text-slate-950 ring-emerald-500'
      : 'bg-card text-slate-700 ring-slate-300 hover:bg-white/5'
  }`;
}

function chipClass(selected: boolean): string {
  return `inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-sm ring-1 ring-inset ${
    selected
      ? 'bg-[#2b3647] text-white ring-[#2b3647]'
      : 'bg-card text-slate-700 ring-slate-300 hover:bg-white/5'
  }`;
}

/** The scenario echoed by the server, so a change keeps every other setting. */
function echoedQuery(alerts: AlertsResponse): AlertsQuery {
  return {
    horizonDays: alerts.horizon_days,
    incomeCertainty: alerts.income_certainty,
    ...(alerts.severity_filter ? { severity: alerts.severity_filter } : {}),
    ...(alerts.category_filter ? { category: alerts.category_filter } : {}),
  };
}

function ScenarioControls({
  alerts,
  disabled,
  onChange,
}: {
  alerts: AlertsResponse | null;
  disabled: boolean;
  onChange: (change: AlertsQuery) => void;
}) {
  return (
    <div className="flex flex-wrap items-center gap-4">
      <div role="group" aria-label="Horizon" className="flex flex-wrap gap-1">
        {STS_HORIZON_PRESETS.map((days) => (
          <button
            key={days}
            type="button"
            className={toggleClass(alerts?.horizon_days === days)}
            aria-pressed={alerts?.horizon_days === days}
            disabled={disabled}
            onClick={() => {
              onChange({ horizonDays: days });
            }}
          >
            {HORIZON_LABELS[days]}
          </button>
        ))}
      </div>
      <div role="group" aria-label="Income certainty" className="flex flex-wrap gap-1">
        {CERTAINTY_OPTIONS.map((option) => (
          <button
            key={option.value}
            type="button"
            className={toggleClass(alerts?.income_certainty === option.value)}
            aria-pressed={alerts?.income_certainty === option.value}
            disabled={disabled}
            onClick={() => {
              onChange({ incomeCertainty: option.value });
            }}
          >
            {option.label}
          </button>
        ))}
      </div>
      {alerts?.includes_estimated_income ? (
        <span
          className="inline-flex items-center rounded-full bg-amber-500/20 px-2 py-0.5 text-xs font-medium text-amber-200 ring-1 ring-amber-500/30 ring-inset"
          data-testid="estimated-income-badge"
        >
          ⚠ Includes estimated income — not guaranteed
        </span>
      ) : null}
    </div>
  );
}

function SeverityBadge({ severity }: { severity: AlertSeverity }) {
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-semibold ring-1 ring-inset ${SEVERITY_BADGE_CLASSES[severity]}`}
      data-severity={severity}
    >
      <span aria-hidden="true">{SEVERITY_ICONS[severity]}</span>
      {SEVERITY_LABELS[severity]}
    </span>
  );
}

function Filters({
  alerts,
  onChange,
}: {
  alerts: AlertsResponse;
  onChange: (change: { severity?: AlertSeverity; category?: AlertCategory }) => void;
}) {
  const { summary, severity_filter: severity, category_filter: category } = alerts;
  return (
    <section aria-label="Alert summary" className="space-y-3">
      <div role="group" aria-label="Severity" className="flex flex-wrap gap-2">
        <button
          type="button"
          className={chipClass(severity === null)}
          aria-pressed={severity === null}
          onClick={() => {
            onChange(category ? { category } : {});
          }}
        >
          All <span className="font-semibold tabular-nums">{summary.total_count}</span>
        </button>
        {ALERT_SEVERITIES.map((level) => (
          <button
            key={level}
            type="button"
            className={chipClass(severity === level)}
            aria-pressed={severity === level}
            data-testid={`severity-${level}`}
            onClick={() => {
              onChange({ severity: level, ...(category ? { category } : {}) });
            }}
          >
            <span aria-hidden="true">{SEVERITY_ICONS[level]}</span>
            {SEVERITY_LABELS[level]}
            <span className="font-semibold tabular-nums">{severityCount(summary, level)}</span>
          </button>
        ))}
      </div>
      {summary.total_count > 0 ? (
        <div role="group" aria-label="Category" className="flex flex-wrap gap-2">
          <button
            type="button"
            className={chipClass(category === null)}
            aria-pressed={category === null}
            onClick={() => {
              onChange(severity ? { severity } : {});
            }}
          >
            All categories
          </button>
          {categoryChips(summary, category).map((item) => (
            <button
              key={item}
              type="button"
              className={chipClass(category === item)}
              aria-pressed={category === item}
              onClick={() => {
                onChange({ category: item, ...(severity ? { severity } : {}) });
              }}
            >
              {CATEGORY_LABELS[item]}
              <span className="font-semibold tabular-nums">{summary.by_category[item]}</span>
            </button>
          ))}
        </div>
      ) : null}
    </section>
  );
}

function AlertCard({ alert }: { alert: FinancialAlert }) {
  const facts = visibleEvidence(alert);
  const references = referenceEvidence(alert);
  const headingId = `alert-${alert.alert_key.replaceAll(':', '-')}`;
  return (
    <li>
      <article
        aria-labelledby={headingId}
        className={`rounded-lg border border-l-4 border-slate-200 bg-card p-4 ${SEVERITY_CARD_CLASSES[alert.severity]}`}
        data-alert-key={alert.alert_key}
      >
        <div className="flex flex-wrap items-center gap-2 text-xs text-slate-600">
          <SeverityBadge severity={alert.severity} />
          <span className="font-medium">{CATEGORY_LABELS[alert.category]}</span>
          {alert.relevant_date ? <span>· {formatDay(alert.relevant_date)}</span> : null}
        </div>
        <h3 id={headingId} className="mt-2 font-semibold break-words text-slate-900">
          {alert.title}
        </h3>
        <p className="mt-1 text-sm text-slate-700">{alert.explanation}</p>
        {facts.length > 0 ? (
          <dl className="mt-3 grid grid-cols-1 gap-x-6 text-sm sm:grid-cols-2">
            {facts.map((item) => (
              <div
                key={item.key}
                className="flex items-baseline justify-between gap-3 border-b border-slate-100 py-1"
              >
                <dt className="text-slate-600">{evidenceLabel(item.key)}</dt>
                <dd className="text-right font-medium break-words text-slate-900 tabular-nums">
                  {formatEvidenceValue(item)}
                </dd>
              </div>
            ))}
          </dl>
        ) : null}
        <p className="mt-3 rounded-md bg-slate-50 px-3 py-2 text-sm text-slate-800">
          <span className="font-medium">Next step: </span>
          {alert.action_hint}
        </p>
        {references.length > 0 ? (
          <details className="mt-2 text-xs text-slate-500">
            <summary className="cursor-pointer">Reference ids</summary>
            <dl className="mt-1 space-y-0.5">
              {references.map((item) => (
                <div key={item.key} className="flex flex-wrap gap-x-2">
                  <dt>{evidenceLabel(item.key)}</dt>
                  <dd className="font-mono break-all">{String(item.value)}</dd>
                </div>
              ))}
            </dl>
          </details>
        ) : null}
      </article>
    </li>
  );
}

function AlertList({ alerts, onShowAll }: { alerts: AlertsResponse; onShowAll: () => void }) {
  if (alerts.summary.total_count === 0) {
    return (
      <div
        className="rounded-lg border border-emerald-500/30 bg-emerald-500/10 p-5 text-emerald-200"
        data-testid="alerts-empty"
      >
        <p className="font-medium">✓ No alerts</p>
        <p className="mt-1 text-sm">
          Nothing to flag through {formatDay(alerts.horizon_end_date)}: no projected shortfall,
          no stale balances, no overdue items and no budget running ahead.
        </p>
      </div>
    );
  }
  if (alerts.alerts.length === 0) {
    return (
      <div className="rounded-xl border border-line bg-card p-5" data-testid="alerts-empty">
        <p className="font-medium text-slate-800">No alerts match this filter.</p>
        <button
          type="button"
          className="mt-2 rounded-md border border-slate-300 px-3 py-1 text-sm hover:bg-white/5"
          onClick={onShowAll}
        >
          Show all alerts
        </button>
      </div>
    );
  }
  return (
    <ul aria-label="Alerts" className="space-y-3">
      {alerts.alerts.map((alert) => (
        <AlertCard key={alert.alert_key} alert={alert} />
      ))}
    </ul>
  );
}

export function AlertsPanel({ accessToken }: { accessToken: string }) {
  const [query, setQuery] = useState<AlertsQuery>({});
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
    fetchAlerts(accessToken, query, controller.signal)
      .then((alerts) => {
        setState({ kind: 'ready', alerts });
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

  const alerts = state.kind === 'ready' ? state.alerts : null;
  const scenario = alerts
    ? { horizonDays: alerts.horizon_days, incomeCertainty: alerts.income_certainty }
    : {};
  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-lg font-semibold">Alerts</h2>
        <p className="mt-1 text-sm text-slate-600">
          Early warnings worked out from your balances, scheduled bills and income, budgets and
          transactions. Each one shows the exact figures behind it and a next step in the app.
        </p>
      </div>
      <ScenarioControls
        alerts={alerts}
        disabled={state.kind === 'loading'}
        onChange={(change) => {
          setQuery((current) => ({ ...(alerts ? echoedQuery(alerts) : current), ...change }));
        }}
      />
      {state.kind === 'loading' ? (
        <SkeletonCard label="Checking your finances for alerts…" lines={3} />
      ) : null}
      {state.kind === 'error' ? <InlineError error={state.error} /> : null}
      {alerts ? (
        <>
          <Filters
            alerts={alerts}
            onChange={(filters) => {
              setQuery({ ...scenario, ...filters });
            }}
          />
          <p className="text-xs text-slate-500" data-testid="alerts-scope">
            Showing {String(alerts.filtered_count)} of {String(alerts.summary.total_count)}{' '}
            {alerts.summary.total_count === 1 ? 'alert' : 'alerts'} · today{' '}
            {formatDay(alerts.d0)} · horizon to {formatDay(alerts.horizon_end_date)}
          </p>
          <AlertList
            alerts={alerts}
            onShowAll={() => {
              setQuery(scenario);
            }}
          />
        </>
      ) : null}
    </div>
  );
}
