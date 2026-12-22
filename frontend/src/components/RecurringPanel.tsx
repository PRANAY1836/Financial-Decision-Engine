import { useCallback, useEffect, useState } from 'react';

import {
  listAccounts,
  listCategories,
  listOccurrences,
  listRecurringRules,
  skipOccurrence,
  updateRecurringRule,
  type Account,
  type Category,
  type Occurrence,
  type RecurringRule,
} from '../lib/apiClient.ts';
import {
  describeApiError,
  sessionProblem,
  type DescribedError,
  type SessionProblem,
} from '../lib/apiErrors.ts';
import { formatINR } from '../lib/formatters.ts';
import { CADENCE_LABELS, CERTAINTY_LABELS, SCHEDULE_TYPE_LABELS } from '../lib/labels.ts';
import { browserTimezone, localDate } from '../lib/snapshotForm.ts';
import { AccountsIcon, RecurringIcon } from './icons.tsx';
import { useNav } from '../nav/navContext.ts';
import { secondaryButton } from './formControls.tsx';
import { ManualSettleForm, MatchPicker, RuleForm } from './RecurringForms.tsx';
import { EmptyState, SkeletonCard } from './ui.tsx';
import { InlineError, SessionNotice } from './SessionNotice.tsx';

/** Upcoming list horizon: everything still PENDING up to this many days ahead. */
export const UPCOMING_DAYS = 60;
const OCCURRENCE_PAGE = 200;

interface Lookups {
  accounts: Account[];
  categories: Category[];
}

type Action = { occurrenceId: string; kind: 'match' | 'manual' | 'skip' } | null;

function addDays(isoDate: string, days: number): string {
  const [year, month, day] = isoDate.split('-').map(Number);
  const moved = new Date(Date.UTC(year ?? 2000, (month ?? 1) - 1, (day ?? 1) + days));
  return moved.toISOString().slice(0, 10);
}

function Badge({ className, children }: { className: string; children: string }) {
  return <span className={`rounded px-1.5 py-0.5 text-xs font-medium ${className}`}>{children}</span>;
}

function RuleRow({
  rule,
  accountName,
  busy,
  onToggle,
}: {
  rule: RecurringRule;
  accountName: string;
  busy: boolean;
  onToggle: (rule: RecurringRule) => void;
}) {
  return (
    <li
      aria-label={rule.title}
      className={`flex flex-wrap items-center justify-between gap-3 py-3 ${rule.is_active ? '' : 'text-slate-400'}`}
    >
      <div className="min-w-0 flex-1">
        <p className="font-medium">{rule.title}</p>
        <p className="mt-0.5 flex flex-wrap items-center gap-2 text-xs text-slate-500">
          <span>
            {CADENCE_LABELS[rule.cadence]} from {rule.anchor_date}
            {rule.end_date ? ` until ${rule.end_date}` : ''}
          </span>
          <span>{accountName}</span>
          <Badge className="bg-sky-500/10 text-sky-300">{SCHEDULE_TYPE_LABELS[rule.rule_type]}</Badge>
          {rule.certainty ? (
            <Badge className="bg-violet-500/10 text-violet-400">{CERTAINTY_LABELS[rule.certainty]}</Badge>
          ) : null}
          {rule.is_active ? null : <Badge className="bg-slate-100 text-slate-500">Inactive</Badge>}
        </p>
      </div>
      <span className="font-mono text-sm tabular-nums">{formatINR(rule.amount_inr)}</span>
      <button
        type="button"
        className={secondaryButton}
        disabled={busy}
        aria-label={`${rule.is_active ? 'Deactivate' : 'Reactivate'} ${rule.title}`}
        onClick={() => {
          onToggle(rule);
        }}
      >
        {rule.is_active ? 'Deactivate' : 'Reactivate'}
      </button>
    </li>
  );
}

export function RecurringPanel({ accessToken }: { accessToken: string }) {
  const nav = useNav();
  const [today] = useState(() => localDate(browserTimezone()));
  const [lookups, setLookups] = useState<Lookups | null>(null);
  const [rules, setRules] = useState<RecurringRule[] | null>(null);
  const [occurrences, setOccurrences] = useState<Occurrence[] | null>(null);
  const [showInactive, setShowInactive] = useState(false);
  const [problem, setProblem] = useState<SessionProblem>(null);
  const [error, setError] = useState<DescribedError | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [busy, setBusy] = useState(false);
  const [action, setAction] = useState<Action>(null);

  const handleSessionProblem = useCallback((caught: unknown): boolean => {
    const found = sessionProblem(caught);
    if (found) {
      setProblem(found);
      return true;
    }
    return false;
  }, []);

  const reload = useCallback(() => {
    setAction(null);
    setReloadKey((key) => key + 1);
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    Promise.all([
      listAccounts(accessToken, { includeArchived: true, signal: controller.signal }),
      listCategories(accessToken, { includeArchived: true, signal: controller.signal }),
    ])
      .then(([accounts, categories]) => {
        setLookups({ accounts, categories });
      })
      .catch((caught: unknown) => {
        if (!controller.signal.aborted && !handleSessionProblem(caught)) {
          setError(describeApiError(caught));
        }
      });
    return () => {
      controller.abort();
    };
  }, [accessToken, handleSessionProblem]);

  useEffect(() => {
    const controller = new AbortController();
    Promise.all([
      listRecurringRules(accessToken, { includeInactive: showInactive, signal: controller.signal }),
      listOccurrences(
        accessToken,
        { status: 'PENDING', toDate: addDays(today, UPCOMING_DAYS), limit: OCCURRENCE_PAGE },
        controller.signal,
      ),
    ])
      .then(([loadedRules, loadedOccurrences]) => {
        setRules(loadedRules);
        setOccurrences(loadedOccurrences);
      })
      .catch((caught: unknown) => {
        if (!controller.signal.aborted && !handleSessionProblem(caught)) {
          setError(describeApiError(caught));
        }
      });
    return () => {
      controller.abort();
    };
  }, [accessToken, showInactive, today, reloadKey, handleSessionProblem]);

  async function toggleRule(rule: RecurringRule) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const updated = await updateRecurringRule(accessToken, rule.id, {
        is_active: !rule.is_active,
      });
      const { created, skipped } = updated.materialized;
      setNotice(
        updated.is_active
          ? `Reactivated “${updated.title}”: ${String(created)} upcoming item(s) scheduled.`
          : `Deactivated “${updated.title}”: ${String(skipped)} upcoming item(s) skipped.`,
      );
      reload();
    } catch (caught: unknown) {
      if (!handleSessionProblem(caught)) {
        setError(describeApiError(caught));
      }
    } finally {
      setBusy(false);
    }
  }

  async function confirmSkip(occurrence: Occurrence) {
    setBusy(true);
    setError(null);
    try {
      await skipOccurrence(accessToken, occurrence.id);
      setNotice(`Skipped “${occurrence.title}” on ${occurrence.expected_date}.`);
      reload();
    } catch (caught: unknown) {
      if (!handleSessionProblem(caught)) {
        setError(describeApiError(caught));
        reload();
      }
    } finally {
      setBusy(false);
    }
  }

  if (problem) {
    return <SessionNotice problem={problem} />;
  }

  const accountNames = new Map(lookups?.accounts.map((a) => [a.id, a.name]) ?? []);
  const activeAccounts = lookups?.accounts.filter((a) => !a.is_archived) ?? [];
  const overdue = occurrences?.filter((o) => o.is_overdue) ?? [];
  const upcoming = occurrences?.filter((o) => !o.is_overdue) ?? [];

  function renderOccurrence(occurrence: Occurrence) {
    const open = action?.occurrenceId === occurrence.id ? action.kind : null;
    const incoming = occurrence.occurrence_type === 'INCOME';
    return (
      <li
        key={occurrence.id}
        aria-label={`${occurrence.title}, ${occurrence.expected_date}`}
        className="py-3"
      >
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="min-w-0 flex-1">
            <p className="font-medium">{occurrence.title}</p>
            <p className="mt-0.5 flex flex-wrap items-center gap-2 text-xs text-slate-500">
              <span>{occurrence.expected_date}</span>
              <span>{accountNames.get(occurrence.account_id) ?? 'Unknown account'}</span>
              <Badge className="bg-sky-500/10 text-sky-300">
                {SCHEDULE_TYPE_LABELS[occurrence.occurrence_type]}
              </Badge>
              {occurrence.certainty ? (
                <Badge className="bg-violet-500/10 text-violet-400">
                  {CERTAINTY_LABELS[occurrence.certainty]}
                </Badge>
              ) : null}
              {occurrence.is_overdue ? <Badge className="bg-rose-500/10 text-rose-300">Overdue</Badge> : null}
              {occurrence.rule_id === null ? (
                <Badge className="bg-slate-100 text-slate-600">One-off</Badge>
              ) : null}
            </p>
          </div>
          <span
            className={`font-mono text-sm tabular-nums ${incoming ? 'text-emerald-400' : 'text-rose-400'}`}
          >
            {incoming ? '+ ' : '− '}
            {formatINR(occurrence.expected_amount_inr)}
          </span>
          <div className="flex flex-wrap gap-1">
            <button
              type="button"
              className={secondaryButton}
              disabled={busy}
              aria-expanded={open === 'match'}
              aria-label={`Match transaction for ${occurrence.title} on ${occurrence.expected_date}`}
              onClick={() => {
                setAction(open === 'match' ? null : { occurrenceId: occurrence.id, kind: 'match' });
              }}
            >
              Match transaction
            </button>
            <button
              type="button"
              className={secondaryButton}
              disabled={busy}
              aria-expanded={open === 'manual'}
              aria-label={`Mark ${occurrence.title} on ${occurrence.expected_date} settled manually`}
              onClick={() => {
                setAction(open === 'manual' ? null : { occurrenceId: occurrence.id, kind: 'manual' });
              }}
            >
              Mark settled manually
            </button>
            <button
              type="button"
              className={secondaryButton}
              disabled={busy}
              aria-label={`Skip ${occurrence.title} on ${occurrence.expected_date}`}
              onClick={() => {
                setAction({ occurrenceId: occurrence.id, kind: 'skip' });
              }}
            >
              Skip
            </button>
          </div>
        </div>
        {open === 'match' ? (
          <MatchPicker
            accessToken={accessToken}
            occurrence={occurrence}
            accountNames={accountNames}
            onSettled={() => {
              setNotice(`Settled “${occurrence.title}” with a matched transaction.`);
              reload();
            }}
            onCancel={() => {
              setAction(null);
            }}
            onSessionProblem={handleSessionProblem}
          />
        ) : null}
        {open === 'manual' ? (
          <ManualSettleForm
            accessToken={accessToken}
            occurrence={occurrence}
            today={today}
            onSettled={() => {
              setNotice(`Marked “${occurrence.title}” settled.`);
              reload();
            }}
            onCancel={() => {
              setAction(null);
            }}
            onSessionProblem={handleSessionProblem}
          />
        ) : null}
        {open === 'skip' ? (
          <div
            role="alertdialog"
            aria-labelledby={`skip-${occurrence.id}`}
            className="mt-2 flex flex-wrap items-center gap-2 rounded-md border border-amber-500/30 bg-amber-500/10 p-3"
          >
            <p id={`skip-${occurrence.id}`} className="text-sm text-amber-200">
              Skip “{occurrence.title}” on {occurrence.expected_date}? It will no longer be expected.
            </p>
            <button
              type="button"
              className={secondaryButton}
              disabled={busy}
              onClick={() => {
                void confirmSkip(occurrence);
              }}
            >
              Confirm skip
            </button>
            <button
              type="button"
              className={secondaryButton}
              disabled={busy}
              onClick={() => {
                setAction(null);
              }}
            >
              Cancel
            </button>
          </div>
        ) : null}
      </li>
    );
  }

  return (
    <div className="space-y-6">
      <h2 className="text-lg font-semibold">Recurring &amp; Upcoming</h2>
      <InlineError error={error} />
      {notice ? (
        <p role="status" className="text-sm text-emerald-300">
          {notice}
        </p>
      ) : null}

      <section aria-labelledby="upcoming-heading" className="space-y-3">
        <h3 id="upcoming-heading" className="font-medium">
          Upcoming &amp; overdue
        </h3>
        <p className="text-xs text-slate-500">
          Pending items up to {String(UPCOMING_DAYS)} days ahead. Settle each one with a matching
          transaction, mark it settled manually, or skip it.
        </p>
        {occurrences === null ? <SkeletonCard label="Loading scheduled items…" lines={3} /> : null}
        {occurrences !== null && occurrences.length === 0 ? (
          <p className="text-sm text-slate-500">Nothing pending in the next {String(UPCOMING_DAYS)} days.</p>
        ) : null}
        {overdue.length > 0 ? (
          <ul aria-label="Overdue" className="divide-y divide-slate-100 text-sm">
            {overdue.map(renderOccurrence)}
          </ul>
        ) : null}
        {upcoming.length > 0 ? (
          <ul aria-label="Upcoming" className="divide-y divide-slate-100 text-sm">
            {upcoming.map(renderOccurrence)}
          </ul>
        ) : null}
      </section>

      <section aria-labelledby="rules-heading" className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 id="rules-heading" className="font-medium">
            Recurring rules
          </h3>
          <label className="flex items-center gap-2 text-sm text-slate-700">
            <input
              type="checkbox"
              name="show_inactive"
              checked={showInactive}
              onChange={(event) => {
                setShowInactive(event.target.checked);
              }}
            />
            Show inactive
          </label>
        </div>
        {rules === null ? <SkeletonCard label="Loading rules…" lines={3} /> : null}
        {rules !== null && rules.length === 0 ? (
          <EmptyState
            icon={<RecurringIcon className="h-5 w-5" />}
            title="No recurring rules yet"
            description="Add rent, salary or subscriptions so they count in your Safe-to-Spend."
            actionLabel={activeAccounts.length === 0 ? 'Add your first account' : 'Add your first rule'}
            onAction={() => {
              if (activeAccounts.length === 0) {
                nav?.goTo('accounts');
              } else {
                document.querySelector<HTMLElement>('form[aria-label="New recurring rule"] input, form[aria-label="New recurring rule"] select')?.focus();
              }
            }}
          />
        ) : null}
        {rules !== null && rules.length > 0 ? (
          <ul aria-label="Recurring rules" className="divide-y divide-slate-100 text-sm">
            {rules.map((rule) => (
              <RuleRow
                key={rule.id}
                rule={rule}
                accountName={accountNames.get(rule.account_id) ?? 'Unknown account'}
                busy={busy}
                onToggle={(selected) => {
                  void toggleRule(selected);
                }}
              />
            ))}
          </ul>
        ) : null}
      </section>

      <section aria-labelledby="new-rule-heading" className="rounded-xl border border-line bg-card shadow-xs p-4">
        <h3 id="new-rule-heading" className="mb-3 font-medium">
          New recurring rule
        </h3>
        {lookups === null ? (
          <SkeletonCard label="Loading accounts…" lines={3} />
        ) : activeAccounts.length === 0 ? (
          <EmptyState
            icon={<AccountsIcon className="h-5 w-5" />}
            title="Add an account first"
            description="Add an account under “Accounts & Balances” before scheduling recurring items."
            actionLabel="Add your first account"
            onAction={nav ? () => { nav.goTo('accounts'); } : null}
          />
        ) : (
          <RuleForm
            accessToken={accessToken}
            accounts={activeAccounts}
            categories={lookups.categories}
            today={today}
            onSaved={(message) => {
              setNotice(message);
              reload();
            }}
            onSessionProblem={handleSessionProblem}
          />
        )}
      </section>
    </div>
  );
}
