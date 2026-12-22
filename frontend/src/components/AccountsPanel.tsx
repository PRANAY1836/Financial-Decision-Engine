import { useCallback, useEffect, useState } from 'react';

import {
  ACCOUNT_TYPES,
  createAccount,
  listAccounts,
  updateAccount,
  type Account,
  type AccountType,
  type AccountUpdate,
} from '../lib/apiClient.ts';
import {
  describeApiError,
  sessionProblem,
  type DescribedError,
  type SessionProblem,
} from '../lib/apiErrors.ts';
import { formatINR } from '../lib/formatters.ts';
import {
  ACCOUNT_TYPE_LABELS,
  BALANCE_BASIS_LABELS,
  BOUNDARY_MODE_LABELS,
} from '../lib/labels.ts';
import { AccountsIcon } from './icons.tsx';
import { Field, inputClass, primaryButton, secondaryButton } from './formControls.tsx';
import { FreshnessBadge } from './FreshnessBadge.tsx';
import { EmptyState, SkeletonCard } from './ui.tsx';
import { InlineError, SessionNotice } from './SessionNotice.tsx';
import { SnapshotForm } from './SnapshotForm.tsx';

function toAccountType(value: string): AccountType {
  return (ACCOUNT_TYPES as readonly string[]).includes(value) ? (value as AccountType) : 'CASH';
}

type LoadState =
  | { kind: 'loading' }
  | { kind: 'ready'; accounts: Account[] }
  | { kind: 'error'; error: DescribedError };

function AccountTypeSelect({
  value,
  onChange,
}: {
  value: AccountType;
  onChange: (value: AccountType) => void;
}) {
  return (
    <select
      className={inputClass}
      value={value}
      onChange={(event) => {
        onChange(toAccountType(event.target.value));
      }}
    >
      {ACCOUNT_TYPES.map((type) => (
        <option key={type} value={type}>
          {ACCOUNT_TYPE_LABELS[type]}
        </option>
      ))}
    </select>
  );
}

function CreateAccountForm({
  accessToken,
  onCreated,
  onSessionProblem,
}: {
  accessToken: string;
  onCreated: () => void;
  onSessionProblem: (error: unknown) => boolean;
}) {
  const [name, setName] = useState('');
  const [type, setType] = useState<AccountType>('BANK_SAVINGS');
  const [nameError, setNameError] = useState<string | undefined>(undefined);
  const [error, setError] = useState<DescribedError | null>(null);
  const [saving, setSaving] = useState(false);

  async function handleSubmit() {
    const trimmed = name.trim();
    if (!trimmed || trimmed.length > 100) {
      setNameError('Enter a name of 1 to 100 characters.');
      return;
    }
    setNameError(undefined);
    setSaving(true);
    try {
      await createAccount(accessToken, { name: trimmed, account_type: type });
      setName('');
      setError(null);
      onCreated();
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
      aria-label="Add account"
      className="grid gap-3 sm:grid-cols-[2fr_1fr_auto] sm:items-start"
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        void handleSubmit();
      }}
    >
      <Field label="Account name" error={nameError}>
        <input
          className={inputClass}
          name="account_name"
          maxLength={100}
          value={name}
          onChange={(event) => {
            setName(event.target.value);
            setError(null);
          }}
        />
      </Field>
      <Field label="Account type">
        <AccountTypeSelect value={type} onChange={setType} />
      </Field>
      <div className="sm:pt-6">
        <button type="submit" className={primaryButton} disabled={saving}>
          {saving ? 'Adding…' : 'Add account'}
        </button>
      </div>
      <div className="sm:col-span-3">
        <InlineError error={error} />
      </div>
    </form>
  );
}

function AccountRow({
  accessToken,
  account,
  onChanged,
  onSessionProblem,
}: {
  accessToken: string;
  account: Account;
  onChanged: () => void;
  onSessionProblem: (error: unknown) => boolean;
}) {
  const [mode, setMode] = useState<'view' | 'edit' | 'snapshot'>('view');
  const [name, setName] = useState(account.name);
  const [type, setType] = useState<AccountType>(account.account_type);
  const [error, setError] = useState<DescribedError | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  async function save(changes: AccountUpdate) {
    setBusy(true);
    setError(null);
    try {
      await updateAccount(accessToken, account.id, changes);
      setMode('view');
      onChanged();
    } catch (caught: unknown) {
      if (!onSessionProblem(caught)) {
        setError(describeApiError(caught));
      }
    } finally {
      setBusy(false);
    }
  }

  const snapshot = account.latest_snapshot;
  return (
    <li
      aria-label={account.name}
      className={`rounded-lg border p-4 ${account.is_archived ? 'border-slate-200 bg-slate-50 text-slate-500' : 'border-slate-200 bg-card'}`}
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="font-medium">
            {account.name}
            {account.is_archived ? <span className="ml-2 text-xs">(archived)</span> : null}
          </h3>
          <p className="text-xs text-slate-500">{ACCOUNT_TYPE_LABELS[account.account_type]}</p>
        </div>
        <div className="text-right">
          <p className="text-lg font-semibold tabular-nums" data-testid="latest-balance">
            {snapshot ? formatINR(snapshot.balance_inr) : '—'}
          </p>
          <FreshnessBadge status={account.freshness_status} ageDays={account.snapshot_age_days} />
        </div>
      </div>
      {snapshot ? (
        <p className="mt-2 text-xs text-slate-600">
          {BALANCE_BASIS_LABELS[snapshot.balance_basis]} ·{' '}
          {BOUNDARY_MODE_LABELS[snapshot.boundary_mode]} · {snapshot.snapshot_date} (
          {snapshot.snapshot_timezone})
        </p>
      ) : null}

      {mode === 'edit' ? (
        <form
          aria-label={`Edit ${account.name}`}
          className="mt-3 grid gap-3 sm:grid-cols-[2fr_1fr_auto]"
          noValidate
          onSubmit={(event) => {
            event.preventDefault();
            const trimmed = name.trim();
            if (!trimmed) {
              setError({ message: 'Enter a name.', code: 'VALIDATION_ERROR', requestId: null });
              return;
            }
            const changes: AccountUpdate = {};
            if (trimmed !== account.name) changes.name = trimmed;
            if (type !== account.account_type) changes.account_type = type;
            if (Object.keys(changes).length === 0) {
              setMode('view');
              return;
            }
            void save(changes);
          }}
        >
          <Field label="Account name">
            <input
              className={inputClass}
              maxLength={100}
              value={name}
              onChange={(event) => {
                setName(event.target.value);
              }}
            />
          </Field>
          <Field label="Account type">
            <AccountTypeSelect value={type} onChange={setType} />
          </Field>
          <div className="flex gap-2 sm:pt-6">
            <button type="submit" className={primaryButton} disabled={busy}>
              Save
            </button>
            <button
              type="button"
              className={secondaryButton}
              onClick={() => {
                setMode('view');
                setName(account.name);
                setType(account.account_type);
              }}
            >
              Cancel
            </button>
          </div>
        </form>
      ) : null}

      {mode === 'snapshot' ? (
        <SnapshotForm
          accessToken={accessToken}
          account={account}
          onRecorded={() => {
            setMode('view');
            setNotice('Snapshot recorded.');
            onChanged();
          }}
          onCancel={() => {
            setMode('view');
          }}
          onSessionProblem={onSessionProblem}
        />
      ) : null}

      {mode === 'view' ? (
        <div className="mt-3 flex flex-wrap items-center gap-2">
          {!account.is_archived ? (
            <>
              <button
                type="button"
                className={secondaryButton}
                onClick={() => {
                  setNotice(null);
                  setMode('snapshot');
                }}
              >
                Record snapshot
              </button>
              <button
                type="button"
                className={secondaryButton}
                onClick={() => {
                  setNotice(null);
                  setMode('edit');
                }}
              >
                Edit
              </button>
            </>
          ) : null}
          <button
            type="button"
            className={secondaryButton}
            disabled={busy}
            onClick={() => {
              setNotice(null);
              void save({ is_archived: !account.is_archived });
            }}
          >
            {account.is_archived ? 'Unarchive' : 'Archive'}
          </button>
          {notice ? <span className="text-sm text-emerald-400">{notice}</span> : null}
        </div>
      ) : null}
      <div className="mt-2">
        <InlineError error={error} />
      </div>
    </li>
  );
}

export function AccountsPanel({ accessToken }: { accessToken: string }) {
  const [state, setState] = useState<LoadState>({ kind: 'loading' });
  const [problem, setProblem] = useState<SessionProblem>(null);
  const [showArchived, setShowArchived] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);

  const reload = useCallback(() => {
    setReloadKey((key) => key + 1);
  }, []);

  const handleSessionProblem = useCallback((error: unknown): boolean => {
    const found = sessionProblem(error);
    if (found) {
      setProblem(found);
      return true;
    }
    return false;
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    listAccounts(accessToken, { includeArchived: showArchived, signal: controller.signal })
      .then((accounts) => {
        setState({ kind: 'ready', accounts });
      })
      .catch((error: unknown) => {
        if (!controller.signal.aborted && !handleSessionProblem(error)) {
          setState({ kind: 'error', error: describeApiError(error) });
        }
      });
    return () => {
      controller.abort();
    };
  }, [accessToken, showArchived, reloadKey, handleSessionProblem]);

  if (problem) {
    return <SessionNotice problem={problem} />;
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-lg font-semibold">Accounts &amp; Balances</h2>
        <label className="flex items-center gap-2 text-sm text-slate-600">
          <input
            type="checkbox"
            checked={showArchived}
            onChange={(event) => {
              setShowArchived(event.target.checked);
            }}
          />
          Show archived
        </label>
      </div>
      <CreateAccountForm
        accessToken={accessToken}
        onCreated={reload}
        onSessionProblem={handleSessionProblem}
      />
      {state.kind === 'loading' ? <SkeletonCard label="Loading accounts…" lines={3} /> : null}
      {state.kind === 'error' ? (
        <div role="alert" className="text-rose-400">
          <p>Could not load accounts: {state.error.message}</p>
          <p className="font-mono text-xs">
            {state.error.code}
            {state.error.requestId ? ` · request ${state.error.requestId}` : ''}
          </p>
        </div>
      ) : null}
      {state.kind === 'ready' && state.accounts.length === 0 ? (
        <EmptyState
          icon={<AccountsIcon className="h-5 w-5" />}
          title="No accounts yet"
          description="Add your bank accounts, cash and wallets, then record their balances."
          actionLabel="Add your first account"
          onAction={() => {
            document.querySelector<HTMLInputElement>('input[name="account_name"]')?.focus();
          }}
        />
      ) : null}
      {state.kind === 'ready' && state.accounts.length > 0 ? (
        <ul aria-label="Accounts" className="space-y-3">
          {state.accounts.map((account) => (
            <AccountRow
              key={`${account.id}:${account.updated_at}:${account.latest_snapshot?.id ?? ''}`}
              accessToken={accessToken}
              account={account}
              onChanged={reload}
              onSessionProblem={handleSessionProblem}
            />
          ))}
        </ul>
      ) : null}
    </div>
  );
}
