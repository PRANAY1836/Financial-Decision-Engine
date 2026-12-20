import { useEffect, useState } from 'react';

import {
  CADENCES,
  CERTAINTIES,
  createRecurringRule,
  getMatchCandidates,
  settleManually,
  settleWithTransaction,
  type Account,
  type Cadence,
  type Category,
  type Certainty,
  type MatchCandidate,
  type Occurrence,
  type ScheduleType,
} from '../lib/apiClient.ts';
import { describeApiError, type DescribedError } from '../lib/apiErrors.ts';
import { formatINR } from '../lib/formatters.ts';
import { CADENCE_LABELS, CERTAINTY_LABELS, MATCH_BAND_LABELS } from '../lib/labels.ts';
import {
  buildManualSettlement,
  buildRuleCreate,
  emptyManualForm,
  emptyRuleForm,
  MAX_NOTE,
  type ManualFormValues,
  type RuleFormValues,
} from '../lib/recurringForm.ts';
import type { FieldErrors } from '../lib/transactionForm.ts';
import { Field, inputClass, primaryButton, secondaryButton } from './formControls.tsx';
import { InlineError } from './SessionNotice.tsx';

const BAND_BADGE: Record<MatchCandidate['band'], string> = {
  HIGH: 'bg-emerald-50 text-emerald-800',
  MEDIUM: 'bg-amber-50 text-amber-800',
  LOW: 'bg-slate-100 text-slate-700',
};

export function RuleForm({
  accessToken,
  accounts,
  categories,
  today,
  onSaved,
  onSessionProblem,
}: {
  accessToken: string;
  accounts: Account[];
  categories: Category[];
  today: string;
  onSaved: (message: string) => void;
  onSessionProblem: (caught: unknown) => boolean;
}) {
  const [values, setValues] = useState<RuleFormValues>(() =>
    emptyRuleForm(today, accounts[0]?.id ?? ''),
  );
  const [errors, setErrors] = useState<FieldErrors<RuleFormValues>>({});
  const [error, setError] = useState<DescribedError | null>(null);
  const [saving, setSaving] = useState(false);

  const matchingCategories = categories.filter(
    (c) => !c.is_archived && c.kind === values.ruleType,
  );

  function set<K extends keyof RuleFormValues>(key: K, value: RuleFormValues[K]) {
    setValues((current) => ({ ...current, [key]: value }));
  }

  async function submit() {
    const built = buildRuleCreate(values);
    if (!built.ok) {
      setErrors(built.errors);
      return;
    }
    setErrors({});
    setError(null);
    setSaving(true);
    try {
      const created = await createRecurringRule(accessToken, built.body);
      setValues(emptyRuleForm(today, values.accountId));
      onSaved(
        `Saved “${created.title}” and scheduled ${String(created.materialized.created)} upcoming item(s).`,
      );
    } catch (caught: unknown) {
      if (!onSessionProblem(caught)) {
        setError(describeApiError(caught));
      }
    } finally {
      setSaving(false);
    }
  }

  return (
    <form
      aria-label="New recurring rule"
      className="grid gap-3 sm:grid-cols-2"
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
      noValidate
    >
      <Field label="Title" error={errors.title}>
        <input
          className={inputClass}
          name="rule_title"
          maxLength={160}
          placeholder="Rent"
          value={values.title}
          onChange={(event) => {
            set('title', event.target.value);
          }}
        />
      </Field>
      <Field label="Type">
        <select
          className={inputClass}
          name="rule_type"
          value={values.ruleType}
          onChange={(event) => {
            const ruleType: ScheduleType = event.target.value === 'INCOME' ? 'INCOME' : 'EXPENSE';
            setValues((current) => ({ ...current, ruleType, categoryId: '' }));
          }}
        >
          <option value="EXPENSE">Expense</option>
          <option value="INCOME">Income</option>
        </select>
      </Field>
      <Field label="Amount (₹)" error={errors.amountInr}>
        <input
          className={inputClass}
          name="rule_amount"
          inputMode="decimal"
          placeholder="25000"
          value={values.amountInr}
          onChange={(event) => {
            set('amountInr', event.target.value);
          }}
        />
      </Field>
      {values.ruleType === 'INCOME' ? (
        <Field
          label="Certainty"
          hint="Estimated income can be left out of cautious plans; confirmed income is counted."
        >
          <select
            className={inputClass}
            name="rule_certainty"
            value={values.certainty}
            onChange={(event) => {
              set(
                'certainty',
                (CERTAINTIES as readonly string[]).includes(event.target.value)
                  ? (event.target.value as Certainty)
                  : 'CONFIRMED',
              );
            }}
          >
            {CERTAINTIES.map((certainty) => (
              <option key={certainty} value={certainty}>
                {CERTAINTY_LABELS[certainty]}
              </option>
            ))}
          </select>
        </Field>
      ) : null}
      <Field label="Repeats">
        <select
          className={inputClass}
          name="rule_cadence"
          value={values.cadence}
          onChange={(event) => {
            const value = event.target.value;
            if ((CADENCES as readonly string[]).includes(value)) {
              set('cadence', value as Cadence);
            }
          }}
        >
          {CADENCES.map((cadence) => (
            <option key={cadence} value={cadence}>
              {CADENCE_LABELS[cadence]}
            </option>
          ))}
        </select>
      </Field>
      <Field
        label="First date"
        error={errors.anchorDate}
        hint="Later dates keep this day of the month (clamped to the month's last day)."
      >
        <input
          type="date"
          className={inputClass}
          name="rule_anchor_date"
          value={values.anchorDate}
          onChange={(event) => {
            set('anchorDate', event.target.value);
          }}
        />
      </Field>
      <Field label="End date (optional)" error={errors.endDate}>
        <input
          type="date"
          className={inputClass}
          name="rule_end_date"
          value={values.endDate}
          onChange={(event) => {
            set('endDate', event.target.value);
          }}
        />
      </Field>
      <Field label="Account" error={errors.accountId}>
        <select
          className={inputClass}
          name="rule_account"
          value={values.accountId}
          onChange={(event) => {
            set('accountId', event.target.value);
          }}
        >
          <option value="">Choose…</option>
          {accounts.map((account) => (
            <option key={account.id} value={account.id}>
              {account.name}
            </option>
          ))}
        </select>
      </Field>
      <Field label="Category (optional)">
        <select
          className={inputClass}
          name="rule_category"
          value={values.categoryId}
          onChange={(event) => {
            set('categoryId', event.target.value);
          }}
        >
          <option value="">Uncategorised</option>
          {matchingCategories.map((category) => (
            <option key={category.id} value={category.id}>
              {category.name}
            </option>
          ))}
        </select>
      </Field>
      <Field label="Note (optional)" error={errors.note}>
        <input
          className={inputClass}
          name="rule_note"
          maxLength={MAX_NOTE}
          value={values.note}
          onChange={(event) => {
            set('note', event.target.value);
          }}
        />
      </Field>
      <div className="flex flex-col justify-end gap-2 sm:col-span-2">
        <InlineError error={error} />
        <div>
          <button type="submit" className={primaryButton} disabled={saving}>
            {saving ? 'Saving…' : 'Save recurring rule'}
          </button>
        </div>
      </div>
    </form>
  );
}

export function MatchPicker({
  accessToken,
  occurrence,
  accountNames,
  onSettled,
  onCancel,
  onSessionProblem,
}: {
  accessToken: string;
  occurrence: Occurrence;
  accountNames: Map<string, string>;
  onSettled: () => void;
  onCancel: () => void;
  onSessionProblem: (caught: unknown) => boolean;
}) {
  const [candidates, setCandidates] = useState<MatchCandidate[] | null>(null);
  const [error, setError] = useState<DescribedError | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let active = true;
    getMatchCandidates(accessToken, occurrence.id)
      .then((found) => {
        if (active) {
          setCandidates(found);
        }
      })
      .catch((caught: unknown) => {
        if (active && !onSessionProblem(caught)) {
          setError(describeApiError(caught));
          setCandidates([]);
        }
      });
    return () => {
      active = false;
    };
  }, [accessToken, occurrence.id, onSessionProblem]);

  async function choose(transactionId: string) {
    setBusy(true);
    setError(null);
    try {
      await settleWithTransaction(accessToken, occurrence.id, transactionId);
      onSettled();
    } catch (caught: unknown) {
      if (!onSessionProblem(caught)) {
        setError(describeApiError(caught));
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <div
      role="region"
      aria-label={`Match a transaction to ${occurrence.title}`}
      className="mt-2 space-y-2 rounded-md border border-slate-200 bg-slate-50 p-3"
    >
      <InlineError error={error} />
      {candidates === null ? <p className="text-sm text-slate-600">Finding matches…</p> : null}
      {candidates !== null && candidates.length === 0 && !error ? (
        <p className="text-sm text-slate-600">
          No matching transactions within a month of {occurrence.expected_date}.
        </p>
      ) : null}
      {candidates !== null && candidates.length > 0 ? (
        <ul aria-label="Match candidates" className="divide-y divide-slate-200 text-sm">
          {candidates.map((candidate) => {
            const txn = candidate.transaction;
            return (
              <li
                key={txn.id}
                aria-label={`${txn.merchant_or_title}, score ${String(candidate.score)}`}
                className="flex flex-wrap items-center justify-between gap-2 py-2"
              >
                <div className="min-w-0">
                  <p className="font-medium">{txn.merchant_or_title}</p>
                  <p className="text-xs text-slate-500">
                    {txn.txn_date} · {accountNames.get(txn.account_id) ?? 'Unknown account'} ·{' '}
                    {formatINR(txn.amount_inr)}
                  </p>
                </div>
                <span
                  className={`rounded px-1.5 py-0.5 text-xs font-medium ${BAND_BADGE[candidate.band]}`}
                >
                  {String(candidate.score)}/100 · {MATCH_BAND_LABELS[candidate.band]}
                </span>
                <button
                  type="button"
                  className={secondaryButton}
                  disabled={busy}
                  aria-label={`Use ${txn.merchant_or_title} on ${txn.txn_date}`}
                  onClick={() => {
                    void choose(txn.id);
                  }}
                >
                  Use this
                </button>
              </li>
            );
          })}
        </ul>
      ) : null}
      <button type="button" className={secondaryButton} disabled={busy} onClick={onCancel}>
        Close
      </button>
    </div>
  );
}

export function ManualSettleForm({
  accessToken,
  occurrence,
  today,
  onSettled,
  onCancel,
  onSessionProblem,
}: {
  accessToken: string;
  occurrence: Occurrence;
  today: string;
  onSettled: () => void;
  onCancel: () => void;
  onSessionProblem: (caught: unknown) => boolean;
}) {
  const [values, setValues] = useState<ManualFormValues>(() =>
    emptyManualForm(today, occurrence.expected_amount_inr),
  );
  const [errors, setErrors] = useState<FieldErrors<ManualFormValues>>({});
  const [error, setError] = useState<DescribedError | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit() {
    const built = buildManualSettlement(values, today);
    if (!built.ok) {
      setErrors(built.errors);
      return;
    }
    setErrors({});
    setError(null);
    setBusy(true);
    try {
      await settleManually(accessToken, occurrence.id, built.body);
      onSettled();
    } catch (caught: unknown) {
      if (!onSessionProblem(caught)) {
        setError(describeApiError(caught));
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <form
      aria-label={`Mark ${occurrence.title} settled`}
      className="mt-2 grid gap-3 rounded-md border border-slate-200 bg-slate-50 p-3 sm:grid-cols-3 sm:items-end"
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
      noValidate
    >
      <Field label="Settled on" error={errors.settledDate}>
        <input
          type="date"
          className={inputClass}
          name="settled_date"
          max={today}
          value={values.settledDate}
          onChange={(event) => {
            setValues((current) => ({ ...current, settledDate: event.target.value }));
          }}
        />
      </Field>
      <Field label="Amount (₹)" error={errors.amountInr}>
        <input
          className={inputClass}
          name="settled_amount"
          inputMode="decimal"
          value={values.amountInr}
          onChange={(event) => {
            setValues((current) => ({ ...current, amountInr: event.target.value }));
          }}
        />
      </Field>
      <Field label="Note (optional)" error={errors.note}>
        <input
          className={inputClass}
          name="settlement_note"
          maxLength={MAX_NOTE}
          value={values.note}
          onChange={(event) => {
            setValues((current) => ({ ...current, note: event.target.value }));
          }}
        />
      </Field>
      <div className="flex flex-wrap items-center gap-2 sm:col-span-3">
        <InlineError error={error} />
        <button type="submit" className={primaryButton} disabled={busy}>
          {busy ? 'Saving…' : 'Mark settled'}
        </button>
        <button type="button" className={secondaryButton} disabled={busy} onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}
