import { useEffect, useRef, useState } from 'react';

import { listAccounts, listCategories, type Account, type Category } from '../lib/apiClient.ts';
import { describeApiError, sessionProblem } from '../lib/apiErrors.ts';
import { browserTimezone, localDate } from '../lib/snapshotForm.ts';
import { CloseIcon } from './icons.tsx';
import { InlineError } from './SessionNotice.tsx';
import { TransactionForm } from './TransactionForms.tsx';
import { EmptyState, SkeletonCard } from './ui.tsx';

type Lookups = { accounts: Account[]; categories: Category[] };

/**
 * A drawer-style dialog that logs a transaction with the same form (and the
 * same POST /transactions call) as the Transactions tab.
 */
export function QuickAddExpense({
  accessToken,
  onClose,
  onLogged,
  onAddAccount,
}: {
  accessToken: string;
  onClose: () => void;
  /** Called after a successful save so the open tab can refresh. */
  onLogged: () => void;
  onAddAccount: () => void;
}) {
  const [lookups, setLookups] = useState<Lookups | null>(null);
  const [error, setError] = useState<{ message: string; code: string } | null>(null);
  const [today] = useState(() => localDate(browserTimezone()));
  const dialogRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const controller = new AbortController();
    Promise.all([
      listAccounts(accessToken, { signal: controller.signal }),
      listCategories(accessToken, { signal: controller.signal }),
    ])
      .then(([accounts, categories]) => {
        setLookups({ accounts: accounts.filter((a) => !a.is_archived), categories });
      })
      .catch((caught: unknown) => {
        if (!controller.signal.aborted) {
          setError(describeApiError(caught));
        }
      });
    return () => {
      controller.abort();
    };
  }, [accessToken]);

  useEffect(() => {
    dialogRef.current?.focus();
    function onKey(event: KeyboardEvent) {
      if (event.key === 'Escape') {
        onClose();
      }
    }
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('keydown', onKey);
    };
  }, [onClose]);

  return (
    <div className="fixed inset-0 z-50 flex justify-end">
      <button
        type="button"
        aria-label="Close log expense"
        tabIndex={-1}
        className="absolute inset-0 cursor-default bg-black/60"
        onClick={onClose}
      />
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="quick-add-heading"
        tabIndex={-1}
        className="relative flex h-full w-full max-w-md flex-col overflow-y-auto border-l border-line bg-card p-6 shadow-2xl outline-none"
      >
        <div className="mb-4 flex items-start justify-between gap-4">
          <div>
            <h2 id="quick-add-heading" className="text-lg font-semibold">
              Log expense
            </h2>
            <p className="mt-1 text-sm text-slate-500">
              Record a transaction without leaving what you are doing.
            </p>
          </div>
          <button
            type="button"
            aria-label="Close"
            onClick={onClose}
            className="rounded-lg p-1.5 text-slate-500 transition-colors duration-150 hover:bg-white/5 hover:text-slate-900"
          >
            <CloseIcon className="h-5 w-5" />
          </button>
        </div>
        {error ? <InlineError error={error} /> : null}
        {lookups === null && !error ? <SkeletonCard label="Loading accounts…" lines={4} /> : null}
        {lookups !== null && lookups.accounts.length === 0 ? (
          <EmptyState
            title="No accounts yet"
            description="Add an account first, then you can log expenses against it."
            actionLabel="Add your first account"
            onAction={() => {
              onClose();
              onAddAccount();
            }}
          />
        ) : null}
        {lookups !== null && lookups.accounts.length > 0 ? (
          <TransactionForm
            accessToken={accessToken}
            accounts={lookups.accounts}
            categories={lookups.categories}
            today={today}
            onSaved={() => {
              onLogged();
              onClose();
            }}
            onSessionProblem={(caught) => {
              const found = sessionProblem(caught);
              if (found) {
                onClose();
              }
              return found !== null;
            }}
          />
        ) : null}
      </div>
    </div>
  );
}
