import { useCallback, useEffect, useState } from 'react';

import {
  deleteBudget,
  listBudgets,
  listCategories,
  setBudget,
  type Budget,
  type Category,
} from '../lib/apiClient.ts';
import {
  describeApiError,
  sessionProblem,
  type DescribedError,
  type SessionProblem,
} from '../lib/apiErrors.ts';
import {
  barWidthPct,
  buildBudgetLimit,
  isValidMonth,
  monthOf,
  monthProgressPct,
  paceStatus,
  shiftMonth,
  type PaceStatus,
} from '../lib/budgetForm.ts';
import { formatINR } from '../lib/formatters.ts';
import { browserTimezone, localDate } from '../lib/snapshotForm.ts';
import { percentOf, utilizationTone } from '../lib/uiMath.ts';
import { useNav } from '../nav/navContext.ts';
import { Field, inputClass, primaryButton, secondaryButton } from './formControls.tsx';
import { BudgetsIcon } from './icons.tsx';
import { InlineError, SessionNotice } from './SessionNotice.tsx';
import { EmptyState, SkeletonCard } from './ui.tsx';
import { TONE_BAR_CLASS } from '../lib/uiMath.ts';

type LoadState =
  | { kind: 'loading' }
  | { kind: 'ready'; budgets: Budget[] }
  | { kind: 'error'; error: DescribedError };

const PACE_LABELS: Record<PaceStatus, string> = {
  over: 'Over budget',
  ahead: 'Ahead of pace',
  'on-track': 'On track',
};
const PACE_BADGE: Record<PaceStatus, string> = {
  over: 'bg-rose-500/10 text-rose-300',
  ahead: 'bg-amber-500/10 text-amber-300',
  'on-track': 'bg-emerald-500/10 text-emerald-300',
};

function PaceBar({ budget, progress }: { budget: Budget; progress: number }) {
  // Colour follows utilisation: emerald below 75 %, amber 75-99 %, rose at 100 % and over.
  const tone = utilizationTone(percentOf(budget.spent_inr, budget.limit_inr) ?? 0);
  const width = barWidthPct(budget.utilization_pct);
  return (
    <div className="mt-2">
      <div
        role="progressbar"
        aria-label={`${budget.category_name} spent`}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={width}
        aria-valuetext={`${budget.utilization_pct}% of the limit used`}
        className="relative h-2 w-full overflow-hidden rounded bg-hover"
      >
        <div
          className={`h-2 transition-[width] duration-500 ease-out ${TONE_BAR_CLASS[tone]}`}
          style={{ width: `${String(width)}%` }}
        />
        <div
          aria-hidden="true"
          title="How far through the month"
          className="absolute top-0 h-2 w-0.5 bg-slate-700"
          style={{ left: `${String(progress)}%` }}
        />
      </div>
    </div>
  );
}

function BudgetRow({
  budget,
  progress,
  busy,
  onSave,
  onDelete,
}: {
  budget: Budget;
  progress: number;
  busy: boolean;
  onSave: (budget: Budget, limitInr: string) => Promise<boolean>;
  onDelete: (budget: Budget) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [limit, setLimit] = useState(budget.limit_inr);
  const [limitError, setLimitError] = useState<string | undefined>();
  const status = paceStatus(budget, progress);

  async function submit() {
    const result = buildBudgetLimit(limit);
    if (!result.ok) {
      setLimitError(result.error);
      return;
    }
    setLimitError(undefined);
    if (await onSave(budget, result.limitInr)) {
      setEditing(false);
    }
  }

  return (
    <li aria-label={budget.category_name} className="py-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0">
          <p className="font-medium">{budget.category_name}</p>
          <p className="mt-0.5 text-xs text-slate-500">
            Spent {formatINR(budget.spent_inr)} of {formatINR(budget.limit_inr)} ·{' '}
            {budget.is_over_budget
              ? `${formatINR(budget.remaining_inr.replace(/^-/, ''))} over`
              : `${formatINR(budget.remaining_inr)} left`}{' '}
            · {budget.utilization_pct}%
          </p>
        </div>
        <div className="flex items-center gap-2">
          <span className={`rounded px-1.5 py-0.5 text-xs font-medium ${PACE_BADGE[status]}`}>
            {PACE_LABELS[status]}
          </span>
          <button
            type="button"
            className={secondaryButton}
            disabled={busy}
            aria-label={`Edit limit for ${budget.category_name}`}
            onClick={() => {
              setLimit(budget.limit_inr);
              setLimitError(undefined);
              setEditing((current) => !current);
            }}
          >
            Edit
          </button>
          <button
            type="button"
            className={secondaryButton}
            disabled={busy}
            aria-label={`Delete budget for ${budget.category_name}`}
            onClick={() => {
              onDelete(budget);
            }}
          >
            Delete
          </button>
        </div>
      </div>
      <PaceBar budget={budget} progress={progress} />
      {editing ? (
        <form
          aria-label={`Edit limit for ${budget.category_name}`}
          className="mt-2 flex flex-wrap items-end gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            void submit();
          }}
          noValidate
        >
          <Field label="Monthly limit (₹)" error={limitError}>
            <input
              className={inputClass}
              name="edit_limit"
              inputMode="decimal"
              value={limit}
              onChange={(event) => {
                setLimit(event.target.value);
              }}
            />
          </Field>
          <button type="submit" className={primaryButton} disabled={busy}>
            Save limit
          </button>
        </form>
      ) : null}
    </li>
  );
}

export function BudgetsPanel({ accessToken }: { accessToken: string }) {
  const nav = useNav();
  const [today] = useState(() => localDate(browserTimezone()));
  const [month, setMonth] = useState(() => monthOf(today));
  const [monthInput, setMonthInput] = useState(month);
  const [categories, setCategories] = useState<Category[] | null>(null);
  const [state, setState] = useState<LoadState>({ kind: 'loading' });
  const [problem, setProblem] = useState<SessionProblem>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<DescribedError | null>(null);
  const [newCategory, setNewCategory] = useState('');
  const [newLimit, setNewLimit] = useState('');
  const [newErrors, setNewErrors] = useState<{ category?: string; limit?: string }>({});
  const [pendingDelete, setPendingDelete] = useState<Budget | null>(null);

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
    listCategories(accessToken, { kind: 'EXPENSE', signal: controller.signal })
      .then(setCategories)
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
    listBudgets(accessToken, month, controller.signal)
      .then((budgets) => {
        setState({ kind: 'ready', budgets });
      })
      .catch((caught: unknown) => {
        if (!controller.signal.aborted && !handleSessionProblem(caught)) {
          setState({ kind: 'error', error: describeApiError(caught) });
        }
      });
    return () => {
      controller.abort();
    };
  }, [accessToken, month, reloadKey, handleSessionProblem]);

  function goTo(next: string) {
    if (next !== month) {
      setState({ kind: 'loading' });
    }
    setMonth(next);
    setMonthInput(next);
    setPendingDelete(null);
    setError(null);
  }

  async function save(categoryId: string, limitInr: string): Promise<boolean> {
    setBusy(true);
    setError(null);
    try {
      await setBudget(accessToken, categoryId, month, limitInr);
      setReloadKey((key) => key + 1);
      return true;
    } catch (caught: unknown) {
      if (!handleSessionProblem(caught)) {
        setError(describeApiError(caught));
      }
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function submitNew() {
    const errors: { category?: string; limit?: string } = {};
    if (!newCategory) {
      errors.category = 'Choose an expense category.';
    }
    const limit = buildBudgetLimit(newLimit);
    if (!limit.ok) {
      errors.limit = limit.error;
    }
    setNewErrors(errors);
    if (!limit.ok || errors.category) {
      return;
    }
    if (await save(newCategory, limit.limitInr)) {
      setNewCategory('');
      setNewLimit('');
    }
  }

  async function confirmDelete() {
    if (!pendingDelete) {
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await deleteBudget(accessToken, pendingDelete.id);
      setPendingDelete(null);
      setReloadKey((key) => key + 1);
    } catch (caught: unknown) {
      if (!handleSessionProblem(caught)) {
        setError(describeApiError(caught));
        setPendingDelete(null);
        setReloadKey((key) => key + 1);
      }
    } finally {
      setBusy(false);
    }
  }

  if (problem) {
    return <SessionNotice problem={problem} />;
  }

  const progress = monthProgressPct(month, today);
  const budgeted = new Set(state.kind === 'ready' ? state.budgets.map((b) => b.category_id) : []);
  const available = (categories ?? []).filter((c) => !c.is_archived && !budgeted.has(c.id));

  return (
    <div className="space-y-6">
      <h2 className="text-lg font-semibold">Budgets</h2>

      <div className="flex flex-wrap items-end gap-2">
        <button
          type="button"
          className={secondaryButton}
          aria-label="Previous month"
          onClick={() => {
            goTo(shiftMonth(month, -1));
          }}
        >
          ←
        </button>
        <Field label="Month">
          <input
            type="month"
            className={inputClass}
            name="month"
            min="2000-01"
            max="2999-12"
            value={monthInput}
            onChange={(event) => {
              const value = event.target.value;
              setMonthInput(value);
              if (isValidMonth(value)) {
                goTo(value);
              }
            }}
          />
        </Field>
        <button
          type="button"
          className={secondaryButton}
          aria-label="Next month"
          onClick={() => {
            goTo(shiftMonth(month, 1));
          }}
        >
          →
        </button>
        <p className="pb-2 text-xs text-slate-500">
          {progress === 0
            ? 'This month has not started.'
            : progress === 100
              ? 'This month is over.'
              : `${String(progress)}% of the month has passed.`}
        </p>
      </div>

      <section aria-labelledby="new-budget-heading" className="rounded-xl border border-line bg-card shadow-xs p-4">
        <h3 id="new-budget-heading" className="mb-3 font-medium">
          Set a monthly limit
        </h3>
        {categories !== null && available.length === 0 ? (
          <p className="text-sm text-slate-600">
            Every active expense category already has a limit for {month}.
          </p>
        ) : (
          <form
            aria-label="Set a monthly limit"
            className="grid gap-3 sm:grid-cols-[1fr_1fr_auto] sm:items-end"
            onSubmit={(event) => {
              event.preventDefault();
              void submitNew();
            }}
            noValidate
          >
            <Field label="Expense category" error={newErrors.category}>
              <select
                className={inputClass}
                name="budget_category"
                value={newCategory}
                onChange={(event) => {
                  setNewCategory(event.target.value);
                }}
              >
                <option value="">Choose…</option>
                {available.map((category) => (
                  <option key={category.id} value={category.id}>
                    {category.name}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Monthly limit (₹)" error={newErrors.limit}>
              <input
                className={inputClass}
                name="budget_limit"
                inputMode="decimal"
                placeholder="12000"
                value={newLimit}
                onChange={(event) => {
                  setNewLimit(event.target.value);
                }}
              />
            </Field>
            <button type="submit" className={primaryButton} disabled={busy}>
              Save budget
            </button>
          </form>
        )}
      </section>

      <section aria-labelledby="budgets-heading" className="space-y-3">
        <h3 id="budgets-heading" className="font-medium">
          Limits for {month}
        </h3>
        <InlineError error={error} />
        {pendingDelete ? (
          <div
            role="alertdialog"
            aria-labelledby="delete-budget-title"
            className="space-y-3 rounded-lg border border-amber-500/30 bg-amber-500/10 p-4"
          >
            <p id="delete-budget-title" className="font-medium text-amber-200">
              Delete the {pendingDelete.category_name} limit for {month}?
            </p>
            <p className="text-sm text-amber-200">Your transactions are not affected.</p>
            <div className="flex gap-2">
              <button
                type="button"
                className={primaryButton}
                disabled={busy}
                onClick={() => {
                  void confirmDelete();
                }}
              >
                Confirm delete
              </button>
              <button
                type="button"
                className={secondaryButton}
                disabled={busy}
                onClick={() => {
                  setPendingDelete(null);
                }}
              >
                Cancel
              </button>
            </div>
          </div>
        ) : null}
        {state.kind === 'loading' ? <SkeletonCard label="Loading budgets…" lines={3} /> : null}
        {state.kind === 'error' ? (
          <div role="alert" className="text-rose-400">
            <p>Could not load budgets: {state.error.message}</p>
            <p className="font-mono text-xs">{state.error.code}</p>
          </div>
        ) : null}
        {state.kind === 'ready' && state.budgets.length === 0 ? (
          <EmptyState
            icon={<BudgetsIcon className="h-5 w-5" />}
            title="No budgets yet"
            description={`No limits set for ${month} yet.`}
            actionLabel={
              categories !== null && available.length === 0 ? 'Add an expense category' : 'Set your first budget'
            }
            onAction={() => {
              if (categories !== null && available.length === 0) {
                nav?.goTo('categories');
              } else {
                document.querySelector<HTMLSelectElement>('select[name="budget_category"]')?.focus();
              }
            }}
          />
        ) : null}
        {state.kind === 'ready' && state.budgets.length > 0 ? (
          <ul aria-label="Budgets" className="divide-y divide-slate-100 text-sm">
            {state.budgets.map((budget) => (
              <BudgetRow
                key={`${budget.id}-${budget.updated_at}`}
                budget={budget}
                progress={progress}
                busy={busy}
                onSave={(selected, limitInr) => save(selected.category_id, limitInr)}
                onDelete={(selected) => {
                  setError(null);
                  setPendingDelete(selected);
                }}
              />
            ))}
          </ul>
        ) : null}
      </section>
    </div>
  );
}
