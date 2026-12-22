import { useCallback, useEffect, useState } from 'react';

import {
  listAccounts,
  listCategories,
  listTransactions,
  TXN_TYPES,
  voidTransaction,
  voidTransfer,
  type Account,
  type Category,
  type Transaction,
  type TxnStatus,
  type TxnType,
} from '../lib/apiClient.ts';
import {
  describeApiError,
  sessionProblem,
  type DescribedError,
  type SessionProblem,
} from '../lib/apiErrors.ts';
import { formatINR } from '../lib/formatters.ts';
import { TXN_STATUS_LABELS, TXN_TYPE_LABELS } from '../lib/labels.ts';
import { browserTimezone, localDate } from '../lib/snapshotForm.ts';
import { MAX_VOID_REASON } from '../lib/transactionForm.ts';
import { AccountsIcon, TransactionsIcon } from './icons.tsx';
import { useNav } from '../nav/navContext.ts';
import { Field, inputClass, primaryButton, secondaryButton } from './formControls.tsx';
import { EmptyState, SkeletonCard } from './ui.tsx';
import { InlineError, SessionNotice } from './SessionNotice.tsx';
import { TransactionForm, TransferForm } from './TransactionForms.tsx';

const PAGE_SIZE = 100;

interface Lookups {
  accounts: Account[];
  categories: Category[];
}

type LoadState =
  | { kind: 'loading' }
  | { kind: 'ready'; transactions: Transaction[] }
  | { kind: 'error'; error: DescribedError };

interface Filters {
  accountId: string;
  txnType: TxnType | '';
  includeVoided: boolean;
}

type EntryMode = 'transaction' | 'transfer';

/** A void waiting for confirmation: a standalone transaction or a whole transfer. */
interface PendingVoid {
  transaction: Transaction;
}

const STATUS_BADGE: Record<TxnStatus, string> = {
  POSTED: 'bg-emerald-500/10 text-emerald-300',
  PENDING: 'bg-amber-500/10 text-amber-300',
  VOIDED: 'bg-slate-100 text-slate-500',
};

function Badge({ className, children }: { className: string; children: string }) {
  return <span className={`rounded px-1.5 py-0.5 text-xs font-medium ${className}`}>{children}</span>;
}

function signedAmount(transaction: Transaction): string {
  const formatted = formatINR(transaction.amount_inr);
  return transaction.direction === 'DEBIT' ? `− ${formatted}` : `+ ${formatted}`;
}

function TransactionRow({
  transaction,
  accountName,
  categoryName,
  busy,
  onVoid,
}: {
  transaction: Transaction;
  accountName: string;
  categoryName: string | null;
  busy: boolean;
  onVoid: (transaction: Transaction) => void;
}) {
  const voided = transaction.status === 'VOIDED';
  const isLeg = transaction.transfer_id !== null;
  const title = transaction.merchant_or_title;
  return (
    <li
      aria-label={`${title}, ${transaction.txn_date}`}
      className={`flex flex-wrap items-center justify-between gap-3 py-3 ${voided ? 'text-slate-400' : ''}`}
    >
      <div className="min-w-0 flex-1">
        <p className={`font-medium ${voided ? 'line-through' : ''}`}>{title}</p>
        <p className="mt-0.5 flex flex-wrap items-center gap-2 text-xs text-slate-500">
          <span>{transaction.txn_date}</span>
          <span>{accountName}</span>
          {categoryName ? <span>{categoryName}</span> : null}
          <Badge className="bg-sky-500/10 text-sky-300">{TXN_TYPE_LABELS[transaction.txn_type]}</Badge>
          <Badge className={STATUS_BADGE[transaction.status]}>
            {TXN_STATUS_LABELS[transaction.status]}
          </Badge>
        </p>
        {transaction.note ? <p className="mt-0.5 text-xs text-slate-500">{transaction.note}</p> : null}
        {voided && transaction.void_reason ? (
          <p className="mt-0.5 text-xs text-slate-500">Void reason: {transaction.void_reason}</p>
        ) : null}
      </div>
      <span
        className={`font-mono text-sm tabular-nums ${
          voided ? '' : transaction.direction === 'DEBIT' ? 'text-rose-400' : 'text-emerald-400'
        }`}
      >
        {signedAmount(transaction)}
      </span>
      {voided ? null : (
        <button
          type="button"
          className={secondaryButton}
          disabled={busy}
          aria-label={`${isLeg ? 'Void transfer' : 'Void'} ${title}`}
          onClick={() => {
            onVoid(transaction);
          }}
        >
          {isLeg ? 'Void transfer' : 'Void'}
        </button>
      )}
    </li>
  );
}

function VoidConfirmation({
  pending,
  busy,
  onConfirm,
  onCancel,
}: {
  pending: PendingVoid;
  busy: boolean;
  onConfirm: (reason: string) => void;
  onCancel: () => void;
}) {
  const [reason, setReason] = useState('');
  const isTransfer = pending.transaction.transfer_id !== null;
  const what = isTransfer
    ? 'this transfer and both of its legs'
    : `“${pending.transaction.merchant_or_title}”`;
  return (
    <div
      role="alertdialog"
      aria-labelledby="void-confirm-title"
      aria-describedby="void-confirm-text"
      className="space-y-3 rounded-lg border border-amber-500/30 bg-amber-500/10 p-4"
    >
      <p id="void-confirm-title" className="font-medium text-amber-200">
        {isTransfer ? 'Void transfer?' : 'Void transaction?'}
      </p>
      <p id="void-confirm-text" className="text-sm text-amber-200">
        This voids {what}. Voided entries stay in your history but no longer count. This cannot be
        undone.
      </p>
      <Field label="Reason (optional)">
        <input
          className={inputClass}
          name="void_reason"
          maxLength={MAX_VOID_REASON}
          value={reason}
          onChange={(event) => {
            setReason(event.target.value);
          }}
        />
      </Field>
      <div className="flex gap-2">
        <button
          type="button"
          className={primaryButton}
          disabled={busy}
          onClick={() => {
            onConfirm(reason.trim());
          }}
        >
          {busy ? 'Voiding…' : 'Confirm void'}
        </button>
        <button type="button" className={secondaryButton} disabled={busy} onClick={onCancel}>
          Cancel
        </button>
      </div>
    </div>
  );
}

export function TransactionsPanel({ accessToken }: { accessToken: string }) {
  const [lookups, setLookups] = useState<Lookups | null>(null);
  const [state, setState] = useState<LoadState>({ kind: 'loading' });
  const [problem, setProblem] = useState<SessionProblem>(null);
  const [filters, setFilters] = useState<Filters>({
    accountId: '',
    txnType: '',
    includeVoided: false,
  });
  const [reloadKey, setReloadKey] = useState(0);
  const [mode, setMode] = useState<EntryMode>('transaction');
  const [pendingVoid, setPendingVoid] = useState<PendingVoid | null>(null);
  const [voiding, setVoiding] = useState(false);
  const [error, setError] = useState<DescribedError | null>(null);
  const [today] = useState(() => localDate(browserTimezone()));
  const nav = useNav();

  const handleSessionProblem = useCallback((caught: unknown): boolean => {
    const found = sessionProblem(caught);
    if (found) {
      setProblem(found);
      return true;
    }
    return false;
  }, []);

  // Accounts and categories (archived ones too, so old entries keep their names).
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
          setState({ kind: 'error', error: describeApiError(caught) });
        }
      });
    return () => {
      controller.abort();
    };
  }, [accessToken, handleSessionProblem]);

  useEffect(() => {
    const controller = new AbortController();
    listTransactions(
      accessToken,
      {
        ...(filters.accountId ? { accountId: filters.accountId } : {}),
        ...(filters.txnType ? { txnType: filters.txnType } : {}),
        includeVoided: filters.includeVoided,
        limit: PAGE_SIZE,
      },
      controller.signal,
    )
      .then((transactions) => {
        setState({ kind: 'ready', transactions });
      })
      .catch((caught: unknown) => {
        if (!controller.signal.aborted && !handleSessionProblem(caught)) {
          setState({ kind: 'error', error: describeApiError(caught) });
        }
      });
    return () => {
      controller.abort();
    };
  }, [accessToken, filters, reloadKey, handleSessionProblem]);

  const reload = useCallback(() => {
    setReloadKey((key) => key + 1);
  }, []);

  async function confirmVoid(reason: string) {
    if (!pendingVoid) {
      return;
    }
    const { transaction } = pendingVoid;
    setVoiding(true);
    setError(null);
    try {
      if (transaction.transfer_id !== null) {
        await voidTransfer(accessToken, transaction.transfer_id, reason || undefined);
      } else {
        await voidTransaction(accessToken, transaction.id, reason || undefined);
      }
      setPendingVoid(null);
      reload();
    } catch (caught: unknown) {
      if (!handleSessionProblem(caught)) {
        setError(describeApiError(caught));
        setPendingVoid(null);
        reload();
      }
    } finally {
      setVoiding(false);
    }
  }

  if (problem) {
    return <SessionNotice problem={problem} />;
  }

  const filtersActive = filters.accountId !== '' || filters.txnType !== '' || filters.includeVoided;
  const accountNames = new Map(lookups?.accounts.map((a) => [a.id, a.name]) ?? []);
  const categoryNames = new Map(lookups?.categories.map((c) => [c.id, c.name]) ?? []);
  const activeAccounts = lookups?.accounts.filter((a) => !a.is_archived) ?? [];

  return (
    <div className="space-y-6">
      <h2 className="text-lg font-semibold">Transactions</h2>

      <section aria-labelledby="new-entry-heading" className="rounded-xl border border-line bg-card shadow-xs p-4">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <h3 id="new-entry-heading" className="font-medium">
            New entry
          </h3>
          <div role="group" aria-label="Entry type" className="flex gap-1">
            {(
              [
                ['transaction', 'Expense, income or refund'],
                ['transfer', 'Transfer'],
              ] as const
            ).map(([value, label]) => (
              <button
                key={value}
                type="button"
                aria-pressed={mode === value}
                className={`rounded-md px-3 py-1 text-sm ${
                  mode === value ? 'bg-emerald-500 text-on-accent' : 'border border-slate-300 hover:bg-hover'
                }`}
                onClick={() => {
                  setMode(value);
                }}
              >
                {label}
              </button>
            ))}
          </div>
        </div>
        {lookups === null ? (
          <SkeletonCard label="Loading accounts…" lines={3} />
        ) : activeAccounts.length === 0 ? (
          <EmptyState
            icon={<AccountsIcon className="h-5 w-5" />}
            title="Add an account first"
            description="Add an account under “Accounts & Balances” before recording transactions."
            actionLabel="Add your first account"
            onAction={nav ? () => { nav.goTo('accounts'); } : null}
          />
        ) : mode === 'transaction' ? (
          <TransactionForm
            accessToken={accessToken}
            accounts={activeAccounts}
            categories={lookups.categories}
            today={today}
            onSaved={reload}
            onSessionProblem={handleSessionProblem}
          />
        ) : (
          <TransferForm
            accessToken={accessToken}
            accounts={activeAccounts}
            today={today}
            onSaved={reload}
            onSessionProblem={handleSessionProblem}
          />
        )}
      </section>

      <section aria-labelledby="history-heading" className="space-y-3">
        <h3 id="history-heading" className="font-medium">
          History
        </h3>
        <div className="grid gap-3 sm:grid-cols-[1fr_1fr_auto] sm:items-end">
          <Field label="Filter by account">
            <select
              className={inputClass}
              name="filter_account"
              value={filters.accountId}
              onChange={(event) => {
                setFilters((current) => ({ ...current, accountId: event.target.value }));
              }}
            >
              <option value="">All accounts</option>
              {lookups?.accounts.map((account) => (
                <option key={account.id} value={account.id}>
                  {account.name}
                  {account.is_archived ? ' (archived)' : ''}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Filter by type">
            <select
              className={inputClass}
              name="filter_type"
              value={filters.txnType}
              onChange={(event) => {
                const value = event.target.value;
                setFilters((current) => ({
                  ...current,
                  txnType: (TXN_TYPES as readonly string[]).includes(value) ? (value as TxnType) : '',
                }));
              }}
            >
              <option value="">All types</option>
              {TXN_TYPES.map((type) => (
                <option key={type} value={type}>
                  {TXN_TYPE_LABELS[type]}
                </option>
              ))}
            </select>
          </Field>
          <label className="flex items-center gap-2 pb-2 text-sm text-slate-700">
            <input
              type="checkbox"
              name="include_voided"
              checked={filters.includeVoided}
              onChange={(event) => {
                setFilters((current) => ({ ...current, includeVoided: event.target.checked }));
              }}
            />
            Show voided
          </label>
        </div>

        <InlineError error={error} />
        {pendingVoid ? (
          <VoidConfirmation
            pending={pendingVoid}
            busy={voiding}
            onConfirm={(reason) => {
              void confirmVoid(reason);
            }}
            onCancel={() => {
              setPendingVoid(null);
            }}
          />
        ) : null}

        {state.kind === 'loading' ? <SkeletonCard label="Loading transactions…" lines={3} /> : null}
        {state.kind === 'error' ? (
          <div role="alert" className="text-rose-400">
            <p>Could not load transactions: {state.error.message}</p>
            <p className="font-mono text-xs">{state.error.code}</p>
          </div>
        ) : null}
        {state.kind === 'ready' && state.transactions.length === 0 ? (
          filtersActive ? (
            <p className="text-sm text-slate-500">No transactions match these filters.</p>
          ) : (
            <EmptyState
              icon={<TransactionsIcon className="h-5 w-5" />}
              title="No transactions yet"
              description="Log your first expense, income or transfer and it will show up here."
              actionLabel="Log your first expense"
              onAction={nav ? nav.openQuickAdd : null}
            />
          )
        ) : null}
        {state.kind === 'ready' && state.transactions.length > 0 ? (
          <ul aria-label="Transactions" className="divide-y divide-slate-100 text-sm">
            {state.transactions.map((transaction) => (
              <TransactionRow
                key={transaction.id}
                transaction={transaction}
                accountName={accountNames.get(transaction.account_id) ?? 'Unknown account'}
                categoryName={
                  transaction.category_id ? (categoryNames.get(transaction.category_id) ?? null) : null
                }
                busy={voiding}
                onVoid={(selected) => {
                  setError(null);
                  setPendingVoid({ transaction: selected });
                }}
              />
            ))}
          </ul>
        ) : null}
        {state.kind === 'ready' && state.transactions.length === PAGE_SIZE ? (
          <p className="text-xs text-slate-500">
            Showing the latest {String(PAGE_SIZE)} entries. Narrow the filters to see older ones.
          </p>
        ) : null}
      </section>
    </div>
  );
}
