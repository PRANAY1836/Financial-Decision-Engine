import { useState } from 'react';

import { recordSnapshot, type Account, type BalanceSnapshot } from '../lib/apiClient.ts';
import { describeApiError, type DescribedError } from '../lib/apiErrors.ts';
import { BALANCE_BASIS_LABELS, BOUNDARY_MODE_LABELS } from '../lib/labels.ts';
import {
  browserTimezone,
  buildSnapshotCreate,
  emptySnapshotForm,
  type SnapshotFieldErrors,
  type SnapshotFormValues,
} from '../lib/snapshotForm.ts';
import { Field, inputClass, primaryButton, secondaryButton } from './formControls.tsx';
import { InlineError } from './SessionNotice.tsx';

interface SnapshotFormProps {
  accessToken: string;
  account: Account;
  onRecorded: (snapshot: BalanceSnapshot) => void;
  onCancel: () => void;
  onSessionProblem: (error: unknown) => boolean;
}

export function SnapshotForm({
  accessToken,
  account,
  onRecorded,
  onCancel,
  onSessionProblem,
}: SnapshotFormProps) {
  const timezone = browserTimezone();
  const [values, setValues] = useState<SnapshotFormValues>(() =>
    emptySnapshotForm(timezone),
  );
  const [errors, setErrors] = useState<SnapshotFieldErrors>({});
  const [submitError, setSubmitError] = useState<DescribedError | null>(null);
  const [saving, setSaving] = useState(false);

  function update<K extends keyof SnapshotFormValues>(key: K, value: SnapshotFormValues[K]) {
    setValues((current) => ({ ...current, [key]: value }));
    setSubmitError(null);
  }

  async function handleSubmit() {
    const result = buildSnapshotCreate(values, timezone);
    if (!result.ok) {
      setErrors(result.errors);
      return;
    }
    setErrors({});
    setSaving(true);
    try {
      onRecorded(await recordSnapshot(accessToken, account.id, result.body));
    } catch (error: unknown) {
      if (!onSessionProblem(error)) {
        setSubmitError(describeApiError(error));
      }
    } finally {
      setSaving(false);
    }
  }

  const headingId = `snapshot-heading-${account.id}`;
  const asOf = values.boundaryMode === 'AS_OF_TIMESTAMP';

  return (
    <form
      aria-labelledby={headingId}
      className="mt-3 grid gap-3 rounded-md border border-slate-200 bg-slate-50 p-4 sm:grid-cols-2"
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        void handleSubmit();
      }}
    >
      <h4 id={headingId} className="text-sm font-semibold sm:col-span-2">
        Record snapshot · {account.name}
      </h4>
      <Field label="Balance (₹ INR)" error={errors.balanceInr} hint="e.g. 12500.50">
        <input
          className={inputClass}
          name="balance_inr"
          inputMode="decimal"
          value={values.balanceInr}
          onChange={(event) => {
            update('balanceInr', event.target.value);
          }}
        />
      </Field>
      <Field label="Balance basis">
        <select
          className={inputClass}
          name="balance_basis"
          value={values.balanceBasis}
          onChange={(event) => {
            update('balanceBasis', event.target.value === 'LEDGER' ? 'LEDGER' : 'AVAILABLE');
          }}
        >
          <option value="AVAILABLE">{BALANCE_BASIS_LABELS.AVAILABLE}</option>
          <option value="LEDGER">{BALANCE_BASIS_LABELS.LEDGER}</option>
        </select>
      </Field>
      <Field label="Boundary">
        <select
          className={inputClass}
          name="boundary_mode"
          value={values.boundaryMode}
          onChange={(event) => {
            const mode = event.target.value;
            update(
              'boundaryMode',
              mode === 'START_OF_DAY' || mode === 'AS_OF_TIMESTAMP' ? mode : 'END_OF_DAY',
            );
          }}
        >
          <option value="START_OF_DAY">{BOUNDARY_MODE_LABELS.START_OF_DAY}</option>
          <option value="AS_OF_TIMESTAMP">{BOUNDARY_MODE_LABELS.AS_OF_TIMESTAMP}</option>
          <option value="END_OF_DAY">{BOUNDARY_MODE_LABELS.END_OF_DAY}</option>
        </select>
      </Field>
      {asOf ? (
        <Field
          label="Date and time"
          error={errors.snapshotDateTime}
          hint={`Your local time (${timezone})`}
        >
          <input
            className={inputClass}
            name="snapshot_time_at"
            type="datetime-local"
            step={1}
            value={values.snapshotDateTime}
            onChange={(event) => {
              update('snapshotDateTime', event.target.value);
            }}
          />
        </Field>
      ) : (
        <Field
          label="Date"
          error={errors.snapshotDate}
          hint="Calendar date in your profile timezone"
        >
          <input
            className={inputClass}
            name="snapshot_date"
            type="date"
            value={values.snapshotDate}
            onChange={(event) => {
              update('snapshotDate', event.target.value);
            }}
          />
        </Field>
      )}
      <div className="sm:col-span-2">
        <Field label="Note (optional)" error={errors.note}>
          <input
            className={inputClass}
            name="note"
            maxLength={280}
            value={values.note}
            onChange={(event) => {
              update('note', event.target.value);
            }}
          />
        </Field>
      </div>
      <div className="flex flex-wrap items-center gap-3 sm:col-span-2">
        <button type="submit" className={primaryButton} disabled={saving}>
          {saving ? 'Saving…' : 'Save snapshot'}
        </button>
        <button type="button" className={secondaryButton} onClick={onCancel}>
          Cancel
        </button>
        <InlineError error={submitError} />
      </div>
    </form>
  );
}
