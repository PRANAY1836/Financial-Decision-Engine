import { useEffect, useState } from 'react';

import { useAuth } from '../auth/authContext.ts';
import {
  DELETION_ALREADY_REQUESTED,
  DELETION_CONFIRM_PHRASE,
  fetchDeletionStatus,
  requestAccountDeletion,
  type DeletionRequest,
} from '../lib/apiClient.ts';
import {
  describeApiError,
  sessionProblem,
  type DescribedError,
  type SessionProblem,
} from '../lib/apiErrors.ts';
import { isDeletionConfirmed } from '../lib/deletionView.ts';
import { DeletionStatusCard } from './DeletionStatusCard.tsx';
import { SkeletonCard } from './ui.tsx';
import { InlineError, SessionNotice } from './SessionNotice.tsx';

type LoadState =
  | { kind: 'loading' }
  | { kind: 'none' }
  | { kind: 'requested'; request: DeletionRequest | null }
  | { kind: 'error'; error: DescribedError };

function DeleteAccountForm({
  accessToken,
  onRequested,
}: {
  accessToken: string;
  onRequested: (request: DeletionRequest | null) => void;
}) {
  const [phrase, setPhrase] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<DescribedError | null>(null);
  const confirmed = isDeletionConfirmed(phrase);

  return (
    <form
      className="space-y-4 rounded-lg border border-rose-500/30 bg-card p-5 shadow-sm"
      aria-labelledby="delete-account-heading"
      onSubmit={(submit) => {
        submit.preventDefault();
        if (!confirmed || submitting) {
          return;
        }
        setSubmitting(true);
        setError(null);
        requestAccountDeletion(accessToken)
          .then((request) => {
            onRequested(request);
          })
          .catch((caught: unknown) => {
            setSubmitting(false);
            const described = describeApiError(caught);
            if (described.code === DELETION_ALREADY_REQUESTED) {
              onRequested(null); // already on its way: show the live status instead
              return;
            }
            setError(described);
          });
      }}
    >
      <h3 id="delete-account-heading" className="text-base font-semibold text-rose-300">
        Delete account
      </h3>
      <div className="space-y-2 text-sm text-slate-700">
        <p className="font-medium text-rose-300">
          This permanently deletes your account and all of its financial data. It cannot be
          undone.
        </p>
        <ul className="list-disc space-y-1 pl-5">
          <li>
            Every account, balance snapshot, transaction, transfer, budget, recurring rule,
            savings goal, CSV import, purchase scenario and activity record is erased.
          </li>
          <li>Your sign-in is removed: you will not be able to sign in again.</li>
          <li>
            The moment you confirm, the app locks: every page shows the deletion status until
            it is complete.
          </li>
        </ul>
      </div>
      <label className="flex flex-col gap-1 text-sm">
        <span className="font-medium text-slate-700">
          Type <span className="font-mono">{DELETION_CONFIRM_PHRASE}</span> to confirm
        </span>
        <input
          className="w-48 rounded-md border border-slate-300 px-2 py-1.5 font-mono text-sm"
          value={phrase}
          autoComplete="off"
          spellCheck={false}
          aria-describedby="delete-account-hint"
          onChange={(change) => {
            setPhrase(change.target.value);
          }}
        />
        <span id="delete-account-hint" className="text-xs text-slate-500">
          Capital letters, exactly as shown.
        </span>
      </label>
      <InlineError error={error} />
      <button
        type="submit"
        className="rounded-md bg-rose-500 px-3 py-1.5 text-sm font-medium text-on-accent hover:bg-danger-hover disabled:cursor-not-allowed disabled:opacity-50"
        disabled={!confirmed || submitting}
      >
        {submitting ? 'Requesting deletion…' : 'Permanently delete my account'}
      </button>
    </form>
  );
}

export function AccountPanel({ accessToken }: { accessToken: string }) {
  const { signOut } = useAuth();
  const [state, setState] = useState<LoadState>({ kind: 'loading' });
  const [problem, setProblem] = useState<SessionProblem>(null);

  useEffect(() => {
    const controller = new AbortController();
    fetchDeletionStatus(accessToken, controller.signal)
      .then((request) => {
        setState(request ? { kind: 'requested', request } : { kind: 'none' });
      })
      .catch((caught: unknown) => {
        if (controller.signal.aborted) {
          return;
        }
        const found = sessionProblem(caught);
        if (found) {
          setProblem(found);
        } else {
          setState({ kind: 'error', error: describeApiError(caught) });
        }
      });
    return () => {
      controller.abort();
    };
  }, [accessToken]);

  if (problem) {
    return <SessionNotice problem={problem} />;
  }

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-lg font-semibold">Account &amp; Privacy</h2>
        <p className="mt-1 text-sm text-slate-600">
          Your data belongs to you. You can delete your account and everything in it at any time.
        </p>
      </div>
      {state.kind === 'loading' ? <SkeletonCard label="Loading…" lines={3} /> : null}
      {state.kind === 'error' ? <InlineError error={state.error} /> : null}
      {state.kind === 'none' ? (
        <DeleteAccountForm
          accessToken={accessToken}
          onRequested={(request) => {
            setState({ kind: 'requested', request });
          }}
        />
      ) : null}
      {state.kind === 'requested' ? (
        <section aria-labelledby="deletion-status-heading" className="space-y-3">
          <h3 id="deletion-status-heading" className="text-base font-semibold">
            Account deletion
          </h3>
          <p className="text-sm text-slate-600">
            Deletion has been requested. The rest of the app is locked; this page shows the
            progress.
          </p>
          <DeletionStatusCard
            accessToken={accessToken}
            {...(state.request ? { initial: state.request } : {})}
          />
          <button
            type="button"
            className="rounded-md border border-slate-300 px-3 py-1 text-sm"
            onClick={() => {
              void signOut();
            }}
          >
            Sign out
          </button>
        </section>
      ) : null}
    </div>
  );
}
