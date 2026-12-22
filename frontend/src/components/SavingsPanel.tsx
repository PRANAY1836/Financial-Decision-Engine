import { useCallback, useEffect, useState } from 'react';

import {
  ALLOCATION_STATUSES,
  createAllocation,
  createSavingsGoal,
  listAccounts,
  listAllocations,
  listSavingsGoals,
  updateAllocation,
  updateSavingsGoal,
  type Account,
  type AllocationStatus,
  type SavingsAllocation,
  type SavingsGoal,
} from '../lib/apiClient.ts';
import {
  describeApiError,
  sessionProblem,
  type DescribedError,
  type SessionProblem,
} from '../lib/apiErrors.ts';
import { formatINR } from '../lib/formatters.ts';
import { ALLOCATION_STATUS_LABELS } from '../lib/labels.ts';
import {
  buildAllocationCreate,
  buildGoalCreate,
  emptyAllocationForm,
  emptyGoalForm,
  progressWidthPct,
  type AllocationFormValues,
  type GoalFormValues,
} from '../lib/savingsForm.ts';
import { browserTimezone, localDate } from '../lib/snapshotForm.ts';
import type { FieldErrors } from '../lib/transactionForm.ts';
import { Field, inputClass, primaryButton, secondaryButton } from './formControls.tsx';
import { InlineError, SessionNotice } from './SessionNotice.tsx';
import { SavingsIcon } from './icons.tsx';
import { EmptyState, ProgressRing, SkeletonCard } from './ui.tsx';
import { deltaAmount, percentOf, toPaise } from '../lib/uiMath.ts';

type LoadState =
  | { kind: 'loading' }
  | { kind: 'ready'; goals: SavingsGoal[] }
  | { kind: 'error'; error: DescribedError };

/** Reports 401/403 to the panel (returns true) or leaves the error to the caller. */
type SessionHandler = (caught: unknown) => boolean;

const ALLOCATION_BADGE: Record<AllocationStatus, string> = {
  PLANNED: 'bg-sky-500/10 text-sky-300',
  COMPLETED: 'bg-emerald-500/10 text-emerald-300',
  SKIPPED: 'bg-slate-100 text-slate-600',
};

function AccountSelect({
  label,
  name,
  value,
  accounts,
  onChange,
}: {
  label: string;
  name: string;
  value: string;
  accounts: Account[];
  onChange: (value: string) => void;
}) {
  return (
    <Field label={label}>
      <select
        className={inputClass}
        name={name}
        value={value}
        onChange={(event) => {
          onChange(event.target.value);
        }}
      >
        <option value="">None</option>
        {accounts.map((account) => (
          <option key={account.id} value={account.id}>
            {account.name}
          </option>
        ))}
      </select>
    </Field>
  );
}

function GoalFields({
  values,
  errors,
  accounts,
  prefix,
  onChange,
}: {
  values: GoalFormValues;
  errors: FieldErrors<GoalFormValues>;
  accounts: Account[];
  prefix: string;
  onChange: (values: GoalFormValues) => void;
}) {
  const set = (field: keyof GoalFormValues) => (value: string) => {
    onChange({ ...values, [field]: value });
  };
  return (
    <>
      <Field label="Goal name" error={errors.name}>
        <input
          className={inputClass}
          name={`${prefix}_name`}
          value={values.name}
          onChange={(event) => {
            set('name')(event.target.value);
          }}
        />
      </Field>
      <Field label="Target (₹)" error={errors.targetAmountInr}>
        <input
          className={inputClass}
          name={`${prefix}_target`}
          inputMode="decimal"
          placeholder="100000"
          value={values.targetAmountInr}
          onChange={(event) => {
            set('targetAmountInr')(event.target.value);
          }}
        />
      </Field>
      <Field label="Target date (optional)" error={errors.targetDate}>
        <input
          type="date"
          className={inputClass}
          name={`${prefix}_date`}
          min="2000-01-01"
          max="2999-12-31"
          value={values.targetDate}
          onChange={(event) => {
            set('targetDate')(event.target.value);
          }}
        />
      </Field>
      <AccountSelect
        label="Dedicated account (optional)"
        name={`${prefix}_account`}
        value={values.dedicatedAccountId}
        accounts={accounts}
        onChange={set('dedicatedAccountId')}
      />
      <Field label="Note (optional)" error={errors.note}>
        <input
          className={inputClass}
          name={`${prefix}_note`}
          value={values.note}
          onChange={(event) => {
            set('note')(event.target.value);
          }}
        />
      </Field>
    </>
  );
}

function ProgressBar({ goal }: { goal: SavingsGoal }) {
  const width = progressWidthPct(goal.progress_pct);
  return (
    <div
      role="progressbar"
      aria-label={`${goal.name} progress`}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={width}
      aria-valuetext={`${goal.progress_pct}% of the target earmarked`}
      className="mt-2 h-2 w-full overflow-hidden rounded bg-hover"
    >
      <div
        className={`h-2 transition-[width] duration-500 ease-out ${goal.is_archived ? 'bg-slate-400' : 'bg-emerald-500'}`}
        style={{ width: `${String(width)}%` }}
      />
    </div>
  );
}

function Allocations({
  accessToken,
  goal,
  accounts,
  today,
  onSessionProblem,
  onTotalsChanged,
}: {
  accessToken: string;
  goal: SavingsGoal;
  accounts: Account[];
  today: string;
  onSessionProblem: SessionHandler;
  onTotalsChanged: () => void;
}) {
  const [allocations, setAllocations] = useState<SavingsAllocation[] | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [values, setValues] = useState<AllocationFormValues>(() => emptyAllocationForm(today));
  const [errors, setErrors] = useState<FieldErrors<AllocationFormValues>>({});
  const [error, setError] = useState<DescribedError | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    listAllocations(accessToken, goal.id, controller.signal)
      .then(setAllocations)
      .catch((caught: unknown) => {
        if (!controller.signal.aborted && !onSessionProblem(caught)) {
          setError(describeApiError(caught));
        }
      });
    return () => {
      controller.abort();
    };
  }, [accessToken, goal.id, reloadKey, onSessionProblem]);

  async function run(action: () => Promise<unknown>): Promise<boolean> {
    setBusy(true);
    setError(null);
    try {
      await action();
      setReloadKey((key) => key + 1);
      onTotalsChanged();
      return true;
    } catch (caught: unknown) {
      if (!onSessionProblem(caught)) {
        setError(describeApiError(caught));
      }
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function submit() {
    const result = buildAllocationCreate(values);
    if (!result.ok) {
      setErrors(result.errors);
      return;
    }
    setErrors({});
    if (await run(() => createAllocation(accessToken, goal.id, result.body))) {
      setValues(emptyAllocationForm(today));
    }
  }

  const accountName = (id: string | null) =>
    id ? (accounts.find((account) => account.id === id)?.name ?? 'Archived account') : null;

  return (
    <div className="mt-3 space-y-3 rounded-md bg-slate-50 p-3">
      <InlineError error={error} />
      {allocations === null && !error ? (
        <p className="text-slate-600">Loading allocations…</p>
      ) : null}
      {allocations !== null && allocations.length === 0 ? (
        <p className="text-slate-500">No allocations yet.</p>
      ) : null}
      {allocations !== null && allocations.length > 0 ? (
        <ul aria-label={`Allocations for ${goal.name}`} className="divide-y divide-slate-200">
          {allocations.map((allocation) => {
            const label = `${formatINR(allocation.amount_inr)} on ${allocation.allocation_date}`;
            const source = accountName(allocation.source_account_id);
            return (
              <li
                key={allocation.id}
                aria-label={label}
                className="flex flex-wrap items-center justify-between gap-2 py-2"
              >
                <div>
                  <p className="font-medium">{label}</p>
                  <p className="text-xs text-slate-500">
                    Earmark{source ? ` from ${source}` : ''}
                    {allocation.note ? ` · ${allocation.note}` : ''}
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  <span
                    className={`rounded px-1.5 py-0.5 text-xs font-medium ${ALLOCATION_BADGE[allocation.status]}`}
                  >
                    {ALLOCATION_STATUS_LABELS[allocation.status]}
                  </span>
                  <select
                    aria-label={`Status of ${label}`}
                    className="rounded-md border border-slate-300 px-2 py-1 text-sm"
                    value={allocation.status}
                    disabled={busy || goal.is_archived}
                    onChange={(event) => {
                      const status = event.target.value as AllocationStatus;
                      void run(() =>
                        updateAllocation(accessToken, allocation.id, {
                          status,
                        }),
                      );
                    }}
                  >
                    {ALLOCATION_STATUSES.map((status) => (
                      <option key={status} value={status}>
                        {ALLOCATION_STATUS_LABELS[status]}
                      </option>
                    ))}
                  </select>
                </div>
              </li>
            );
          })}
        </ul>
      ) : null}
      {goal.is_archived ? (
        <p className="text-xs text-slate-500">Unarchive this goal to change its allocations.</p>
      ) : (
        <form
          aria-label={`Add an allocation to ${goal.name}`}
          className="grid gap-3 sm:grid-cols-2"
          onSubmit={(event) => {
            event.preventDefault();
            void submit();
          }}
          noValidate
        >
          <Field label="Allocation date" error={errors.allocationDate}>
            <input
              type="date"
              className={inputClass}
              name="allocation_date"
              min="2000-01-01"
              max="2999-12-31"
              value={values.allocationDate}
              onChange={(event) => {
                setValues({ ...values, allocationDate: event.target.value });
              }}
            />
          </Field>
          <Field label="Amount (₹)" error={errors.amountInr}>
            <input
              className={inputClass}
              name="allocation_amount"
              inputMode="decimal"
              placeholder="5000"
              value={values.amountInr}
              onChange={(event) => {
                setValues({ ...values, amountInr: event.target.value });
              }}
            />
          </Field>
          <AccountSelect
            label="From account (optional)"
            name="allocation_account"
            value={values.sourceAccountId}
            accounts={accounts}
            onChange={(sourceAccountId) => {
              setValues({ ...values, sourceAccountId });
            }}
          />
          <Field label="Note (optional)" error={errors.note}>
            <input
              className={inputClass}
              name="allocation_note"
              value={values.note}
              onChange={(event) => {
                setValues({ ...values, note: event.target.value });
              }}
            />
          </Field>
          <div>
            <button type="submit" className={primaryButton} disabled={busy}>
              Add allocation
            </button>
          </div>
        </form>
      )}
    </div>
  );
}

function GoalCard({
  accessToken,
  goal,
  accounts,
  today,
  onSessionProblem,
  onChanged,
}: {
  accessToken: string;
  goal: SavingsGoal;
  accounts: Account[];
  today: string;
  onSessionProblem: SessionHandler;
  onChanged: () => void;
}) {
  const [editing, setEditing] = useState(false);
  const [open, setOpen] = useState(false);
  const [values, setValues] = useState<GoalFormValues>(emptyGoalForm);
  const [errors, setErrors] = useState<FieldErrors<GoalFormValues>>({});
  const [error, setError] = useState<DescribedError | null>(null);
  const [busy, setBusy] = useState(false);

  async function save(action: () => Promise<unknown>): Promise<boolean> {
    setBusy(true);
    setError(null);
    try {
      await action();
      onChanged();
      return true;
    } catch (caught: unknown) {
      if (!onSessionProblem(caught)) {
        setError(describeApiError(caught));
      }
      return false;
    } finally {
      setBusy(false);
    }
  }

  function startEditing() {
    setValues({
      name: goal.name,
      targetAmountInr: goal.target_amount_inr,
      targetDate: goal.target_date ?? '',
      dedicatedAccountId: goal.dedicated_account_id ?? '',
      note: goal.note ?? '',
    });
    setErrors({});
    setEditing((current) => !current);
  }

  async function submitEdit() {
    const result = buildGoalCreate(values);
    if (!result.ok) {
      setErrors(result.errors);
      return;
    }
    setErrors({});
    const body = result.body;
    const changes = {
      name: body.name,
      target_amount_inr: body.target_amount_inr,
      target_date: body.target_date ?? null,
      dedicated_account_id: body.dedicated_account_id ?? null,
      note: body.note ?? null,
    };
    if (await save(() => updateSavingsGoal(accessToken, goal.id, changes))) {
      setEditing(false);
    }
  }

  const account = goal.dedicated_account_id
    ? (accounts.find((item) => item.id === goal.dedicated_account_id)?.name ?? 'Archived account')
    : null;

  const remaining = deltaAmount(goal.earmarked_total_inr, goal.target_amount_inr);

  return (
    <li aria-label={goal.name} className="py-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-4">
          <ProgressRing
            percent={percentOf(goal.earmarked_total_inr, goal.target_amount_inr) ?? 0}
            tone="good"
            label={`${goal.name} ${String(Math.round(percentOf(goal.earmarked_total_inr, goal.target_amount_inr) ?? 0))} percent funded`}
          />
          <div className="min-w-0">
          <p className="font-medium">
            {goal.name}
            {goal.is_archived ? (
              <span className="ml-2 rounded bg-slate-100 px-1.5 py-0.5 text-xs text-slate-600">
                Archived
              </span>
            ) : null}
          </p>
          <p className="mt-0.5 text-xs text-slate-500">
            {formatINR(goal.earmarked_total_inr)} of {formatINR(goal.target_amount_inr)} earmarked ·{' '}
            {goal.progress_pct}% · {formatINR(goal.completed_total_inr)} completed,{' '}
            {formatINR(goal.planned_total_inr)} planned
            {goal.target_date ? ` · by ${goal.target_date}` : ''}
            {account ? ` · ${account}` : ''}
          </p>
          <p className="mt-0.5 text-xs font-medium tabular-nums text-emerald-400">
            {toPaise(remaining) > 0n ? `${formatINR(remaining)} to go` : 'Target reached'}
          </p>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            className={secondaryButton}
            aria-expanded={open}
            aria-label={`Allocations for ${goal.name}`}
            onClick={() => {
              setOpen((current) => !current);
            }}
          >
            Allocations
          </button>
          <button
            type="button"
            className={secondaryButton}
            disabled={busy}
            aria-label={`Edit ${goal.name}`}
            onClick={startEditing}
          >
            Edit
          </button>
          <button
            type="button"
            className={secondaryButton}
            disabled={busy}
            aria-label={`${goal.is_archived ? 'Unarchive' : 'Archive'} ${goal.name}`}
            onClick={() => {
              void save(() =>
                updateSavingsGoal(accessToken, goal.id, {
                  is_archived: !goal.is_archived,
                }),
              );
            }}
          >
            {goal.is_archived ? 'Unarchive' : 'Archive'}
          </button>
        </div>
      </div>
      <ProgressBar goal={goal} />
      <InlineError error={error} />
      {editing ? (
        <form
          aria-label={`Edit ${goal.name}`}
          className="mt-3 grid gap-3 sm:grid-cols-2"
          onSubmit={(event) => {
            event.preventDefault();
            void submitEdit();
          }}
          noValidate
        >
          <GoalFields
            values={values}
            errors={errors}
            accounts={accounts}
            prefix="edit_goal"
            onChange={setValues}
          />
          <div>
            <button type="submit" className={primaryButton} disabled={busy}>
              Save goal
            </button>
          </div>
        </form>
      ) : null}
      {open ? (
        <Allocations
          accessToken={accessToken}
          goal={goal}
          accounts={accounts}
          today={today}
          onSessionProblem={onSessionProblem}
          onTotalsChanged={onChanged}
        />
      ) : null}
    </li>
  );
}

export function SavingsPanel({ accessToken }: { accessToken: string }) {
  const [today] = useState(() => localDate(browserTimezone()));
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [state, setState] = useState<LoadState>({ kind: 'loading' });
  const [includeArchived, setIncludeArchived] = useState(false);
  const [problem, setProblem] = useState<SessionProblem>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [values, setValues] = useState<GoalFormValues>(emptyGoalForm);
  const [errors, setErrors] = useState<FieldErrors<GoalFormValues>>({});
  const [error, setError] = useState<DescribedError | null>(null);
  const [busy, setBusy] = useState(false);

  const handleSessionProblem = useCallback((caught: unknown): boolean => {
    const found = sessionProblem(caught);
    if (found) {
      setProblem(found);
      return true;
    }
    return false;
  }, []);
  const reload = useCallback(() => {
    setReloadKey((key) => key + 1);
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    listAccounts(accessToken, { signal: controller.signal })
      .then(setAccounts)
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
    listSavingsGoals(accessToken, {
      includeArchived,
      signal: controller.signal,
    })
      .then((goals) => {
        setState({ kind: 'ready', goals });
      })
      .catch((caught: unknown) => {
        if (!controller.signal.aborted && !handleSessionProblem(caught)) {
          setState({ kind: 'error', error: describeApiError(caught) });
        }
      });
    return () => {
      controller.abort();
    };
  }, [accessToken, includeArchived, reloadKey, handleSessionProblem]);

  async function submitNew() {
    const result = buildGoalCreate(values);
    if (!result.ok) {
      setErrors(result.errors);
      return;
    }
    setErrors({});
    setBusy(true);
    setError(null);
    try {
      await createSavingsGoal(accessToken, result.body);
      setValues(emptyGoalForm());
      reload();
    } catch (caught: unknown) {
      if (!handleSessionProblem(caught)) {
        setError(describeApiError(caught));
      }
    } finally {
      setBusy(false);
    }
  }

  if (problem) {
    return <SessionNotice problem={problem} />;
  }

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-lg font-semibold">Savings</h2>
        <p className="mt-1 text-sm text-slate-600">
          Earmark money for a goal. Allocations are plans: they never move money or create
          transactions.
        </p>
      </div>

      <section
        aria-labelledby="new-goal-heading"
        className="rounded-xl border border-line bg-card shadow-xs p-4"
      >
        <h3 id="new-goal-heading" className="mb-3 font-medium">
          New savings goal
        </h3>
        <form
          aria-label="New savings goal"
          className="grid gap-3 sm:grid-cols-2"
          onSubmit={(event) => {
            event.preventDefault();
            void submitNew();
          }}
          noValidate
        >
          <GoalFields
            values={values}
            errors={errors}
            accounts={accounts}
            prefix="goal"
            onChange={setValues}
          />
          <div>
            <button type="submit" className={primaryButton} disabled={busy}>
              Create goal
            </button>
          </div>
        </form>
        <div className="mt-3">
          <InlineError error={error} />
        </div>
      </section>

      <section aria-labelledby="goals-heading" className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 id="goals-heading" className="font-medium">
            Goals
          </h3>
          <label className="flex items-center gap-2 text-sm text-slate-600">
            <input
              type="checkbox"
              checked={includeArchived}
              onChange={(event) => {
                setIncludeArchived(event.target.checked);
              }}
            />
            Show archived goals
          </label>
        </div>
        {state.kind === 'loading' ? <SkeletonCard label="Loading goals…" lines={3} /> : null}
        {state.kind === 'error' ? (
          <div role="alert" className="text-rose-400">
            <p>Could not load savings goals: {state.error.message}</p>
            <p className="font-mono text-xs">{state.error.code}</p>
          </div>
        ) : null}
        {state.kind === 'ready' && state.goals.length === 0 ? (
          <EmptyState
            icon={<SavingsIcon className="h-5 w-5" />}
            title="No savings goals yet"
            description="Name a target and earmark money towards it; earmarks are kept out of your Safe-to-Spend."
            actionLabel="Create your first goal"
            onAction={() => {
              document.querySelector<HTMLInputElement>('input[name="goal_name"]')?.focus();
            }}
          />
        ) : null}
        {state.kind === 'ready' && state.goals.length > 0 ? (
          <ul aria-label="Savings goals" className="divide-y divide-slate-100 text-sm">
            {state.goals.map((goal) => (
              <GoalCard
                key={goal.id}
                accessToken={accessToken}
                goal={goal}
                accounts={accounts}
                today={today}
                onSessionProblem={handleSessionProblem}
                onChanged={reload}
              />
            ))}
          </ul>
        ) : null}
      </section>
    </div>
  );
}
