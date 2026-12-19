import { useState } from 'react';

import {
  createTransaction,
  createTransfer,
  STANDALONE_TXN_TYPES,
  type Account,
  type Category,
  type EditableTxnStatus,
  type StandaloneTxnType,
} from '../lib/apiClient.ts';
import { describeApiError, type DescribedError } from '../lib/apiErrors.ts';
import { TXN_TYPE_LABELS } from '../lib/labels.ts';
import {
  buildTransactionCreate,
  buildTransferCreate,
  categoryKindFor,
  emptyTransactionForm,
  emptyTransferForm,
  type FieldErrors,
  type TransactionFormValues,
  type TransferFormValues,
} from '../lib/transactionForm.ts';
import { Field, inputClass, primaryButton } from './formControls.tsx';
import { InlineError } from './SessionNotice.tsx';

interface FormProps {
  accessToken: string;
  /** Active (not archived) accounts only: the API rejects new entries on archived ones. */
  accounts: Account[];
  today: string;
  onSaved: () => void;
  /** 401 / 403 lockout: the panel replaces itself with a session notice. */
  onSessionProblem: (caught: unknown) => boolean;
}

function AccountOptions({ accounts }: { accounts: Account[] }) {
  return (
    <>
      <option value="">Choose an account</option>
      {accounts.map((account) => (
        <option key={account.id} value={account.id}>
          {account.name}
        </option>
      ))}
    </>
  );
}

export function TransactionForm({
  accessToken,
  accounts,
  categories,
  today,
  onSaved,
  onSessionProblem,
}: FormProps & { categories: Category[] }) {
  const [values, setValues] = useState<TransactionFormValues>(() =>
    emptyTransactionForm(today, accounts.length === 1 ? (accounts[0]?.id ?? '') : ''),
  );
  const [errors, setErrors] = useState<FieldErrors<TransactionFormValues>>({});
  const [error, setError] = useState<DescribedError | null>(null);
  const [saving, setSaving] = useState(false);

  const kind = categoryKindFor(values.txnType);
  const usableCategories = categories.filter((c) => c.kind === kind && !c.is_archived);

  function update(changes: Partial<TransactionFormValues>) {
    setValues((current) => ({ ...current, ...changes }));
    setError(null);
  }

  async function submit() {
    const built = buildTransactionCreate(values);
    if (!built.ok) {
      setErrors(built.errors);
      return;
    }
    setErrors({});
    setSaving(true);
    try {
      await createTransaction(accessToken, built.body);
      setValues(emptyTransactionForm(today, values.accountId));
      setError(null);
      onSaved();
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
      aria-label="Add transaction"
      className="space-y-3"
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
    >
      <div className="grid gap-3 sm:grid-cols-3">
        <Field label="Type">
          <select
            className={inputClass}
            name="txn_type"
            value={values.txnType}
            onChange={(event) => {
              const txnType = event.target.value as StandaloneTxnType;
              // A category of the other kind would be rejected: clear it.
              const keep = categoryKindFor(txnType) === kind;
              update({ txnType, ...(keep ? {} : { categoryId: '' }) });
            }}
          >
            {STANDALONE_TXN_TYPES.map((type) => (
              <option key={type} value={type}>
                {TXN_TYPE_LABELS[type]}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Account" error={errors.accountId}>
          <select
            className={inputClass}
            name="account_id"
            value={values.accountId}
            onChange={(event) => {
              update({ accountId: event.target.value });
            }}
          >
            <AccountOptions accounts={accounts} />
          </select>
        </Field>
        <Field label="Amount (₹)" error={errors.amountInr}>
          <input
            className={inputClass}
            name="amount_inr"
            inputMode="decimal"
            autoComplete="off"
            value={values.amountInr}
            onChange={(event) => {
              update({ amountInr: event.target.value });
            }}
          />
        </Field>
        <Field label="Date" error={errors.txnDate}>
          <input
            className={inputClass}
            type="date"
            name="txn_date"
            value={values.txnDate}
            onChange={(event) => {
              update({ txnDate: event.target.value });
            }}
          />
        </Field>
        <Field label="Merchant or title" error={errors.merchantOrTitle}>
          <input
            className={inputClass}
            name="merchant_or_title"
            maxLength={160}
            value={values.merchantOrTitle}
            onChange={(event) => {
              update({ merchantOrTitle: event.target.value });
            }}
          />
        </Field>
        <Field label="Category">
          <select
            className={inputClass}
            name="category_id"
            value={values.categoryId}
            onChange={(event) => {
              update({ categoryId: event.target.value });
            }}
          >
            <option value="">Uncategorised</option>
            {usableCategories.map((category) => (
              <option key={category.id} value={category.id}>
                {category.name}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Status">
          <select
            className={inputClass}
            name="status"
            value={values.status}
            onChange={(event) => {
              update({ status: event.target.value as EditableTxnStatus });
            }}
          >
            <option value="POSTED">Posted</option>
            <option value="PENDING">Pending</option>
          </select>
        </Field>
        <div className="sm:col-span-2">
          <Field label="Note (optional)" error={errors.note}>
            <input
              className={inputClass}
              name="note"
              maxLength={280}
              value={values.note}
              onChange={(event) => {
                update({ note: event.target.value });
              }}
            />
          </Field>
        </div>
      </div>
      <InlineError error={error} />
      <button type="submit" className={primaryButton} disabled={saving}>
        {saving ? 'Saving…' : `Add ${TXN_TYPE_LABELS[values.txnType].toLowerCase()}`}
      </button>
    </form>
  );
}

export function TransferForm({ accessToken, accounts, today, onSaved, onSessionProblem }: FormProps) {
  const [values, setValues] = useState<TransferFormValues>(() => emptyTransferForm(today));
  const [errors, setErrors] = useState<FieldErrors<TransferFormValues>>({});
  const [error, setError] = useState<DescribedError | null>(null);
  const [saving, setSaving] = useState(false);

  function update(changes: Partial<TransferFormValues>) {
    setValues((current) => ({ ...current, ...changes }));
    setError(null);
  }

  async function submit() {
    const built = buildTransferCreate(values);
    if (!built.ok) {
      setErrors(built.errors);
      return;
    }
    setErrors({});
    setSaving(true);
    try {
      await createTransfer(accessToken, built.body);
      setValues(emptyTransferForm(today));
      setError(null);
      onSaved();
    } catch (caught: unknown) {
      if (!onSessionProblem(caught)) {
        setError(describeApiError(caught));
      }
    } finally {
      setSaving(false);
    }
  }

  if (accounts.length < 2) {
    return (
      <p className="text-sm text-slate-600">
        A transfer needs at least two active accounts. Add another account first.
      </p>
    );
  }

  return (
    <form
      aria-label="Transfer between accounts"
      className="space-y-3"
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
    >
      <div className="grid gap-3 sm:grid-cols-3">
        <Field label="From account" error={errors.fromAccountId}>
          <select
            className={inputClass}
            name="from_account_id"
            value={values.fromAccountId}
            onChange={(event) => {
              update({ fromAccountId: event.target.value });
            }}
          >
            <AccountOptions accounts={accounts} />
          </select>
        </Field>
        <Field label="To account" error={errors.toAccountId}>
          <select
            className={inputClass}
            name="to_account_id"
            value={values.toAccountId}
            onChange={(event) => {
              update({ toAccountId: event.target.value });
            }}
          >
            <AccountOptions accounts={accounts} />
          </select>
        </Field>
        <Field label="Transfer amount (₹)" error={errors.amountInr}>
          <input
            className={inputClass}
            name="transfer_amount_inr"
            inputMode="decimal"
            autoComplete="off"
            value={values.amountInr}
            onChange={(event) => {
              update({ amountInr: event.target.value });
            }}
          />
        </Field>
        <Field label="Transfer date" error={errors.transferDate}>
          <input
            className={inputClass}
            type="date"
            name="transfer_date"
            value={values.transferDate}
            onChange={(event) => {
              update({ transferDate: event.target.value });
            }}
          />
        </Field>
        <div className="sm:col-span-2">
          <Field label="Transfer note (optional)" error={errors.note}>
            <input
              className={inputClass}
              name="transfer_note"
              maxLength={280}
              value={values.note}
              onChange={(event) => {
                update({ note: event.target.value });
              }}
            />
          </Field>
        </div>
      </div>
      <InlineError error={error} />
      <button type="submit" className={primaryButton} disabled={saving}>
        {saving ? 'Saving…' : 'Record transfer'}
      </button>
    </form>
  );
}
