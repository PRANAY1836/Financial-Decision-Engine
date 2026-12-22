import { useEffect, useState } from 'react';

import { fetchDeletionStatus, type DeletionRequest } from '../lib/apiClient.ts';
import { formatLocalTimestamp, formatUtcTimestamp } from '../lib/activityView.ts';
import {
  DELETION_STATUS_COPY,
  deletionSteps,
  isDeletionInFlight,
  type DeletionTone,
} from '../lib/deletionView.ts';

/** While a deletion is in flight the card refreshes itself this often. */
export const DELETION_REFRESH_MS = 15_000;

type LoadState =
  | { kind: 'loading' }
  | { kind: 'ready'; request: DeletionRequest | null }
  | { kind: 'error' };

const TONE_CLASSES: Record<DeletionTone, string> = {
  progress: 'border-amber-500/30 bg-amber-500/10 text-amber-200',
  attention: 'border-rose-500/30 bg-rose-500/10 text-rose-200',
  done: 'border-slate-300 bg-slate-50 text-slate-900',
};

export function DeletionSteps({ request }: { request: DeletionRequest }) {
  const copy = DELETION_STATUS_COPY[request.status];
  return (
    <div
      className={`rounded-lg border p-4 ${TONE_CLASSES[copy.tone]}`}
      data-testid="deletion-status"
      data-status={request.status}
    >
      <p className="font-medium">{copy.label}</p>
      <p className="mt-1 text-sm">{copy.description}</p>
      <ol className="mt-3 space-y-1 text-sm">
        {deletionSteps(request).map((step) => (
          <li key={step.key} className="flex flex-wrap items-baseline gap-2">
            <span aria-hidden="true">{step.done ? '✓' : '○'}</span>
            <span className={step.done ? 'font-medium' : 'opacity-70'}>{step.label}</span>
            <span className="sr-only">{step.done ? '(done)' : '(pending)'}</span>
            {step.at ? (
              <time
                dateTime={step.at}
                title={formatUtcTimestamp(step.at)}
                className="text-xs opacity-75"
              >
                {formatLocalTimestamp(step.at)}
              </time>
            ) : null}
          </li>
        ))}
      </ol>
      <p className="mt-2 font-mono text-xs opacity-75">{request.status}</p>
    </div>
  );
}

/**
 * Live status of the caller's account deletion. `GET /me/deletion` keeps working
 * while every other route answers 403 ACCOUNT_DELETION_IN_PROGRESS.
 */
export function DeletionStatusCard({
  accessToken,
  initial,
}: {
  accessToken: string;
  /** A request the caller already has (e.g. just created): shown without a first load. */
  initial?: DeletionRequest;
}) {
  const [state, setState] = useState<LoadState>(
    initial ? { kind: 'ready', request: initial } : { kind: 'loading' },
  );
  const [reload, setReload] = useState(initial ? -1 : 0);

  useEffect(() => {
    if (reload < 0) {
      return undefined; // showing `initial`: the refresh timer below loads later
    }
    const controller = new AbortController();
    fetchDeletionStatus(accessToken, controller.signal)
      .then((request) => {
        setState({ kind: 'ready', request });
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setState({ kind: 'error' });
        }
      });
    return () => {
      controller.abort();
    };
  }, [accessToken, reload]);

  const request = state.kind === 'ready' ? state.request : null;
  const inFlight = isDeletionInFlight(request);
  useEffect(() => {
    if (!inFlight) {
      return undefined;
    }
    const timer = window.setInterval(() => {
      setReload((count) => Math.max(count, 0) + 1);
    }, DELETION_REFRESH_MS);
    return () => {
      window.clearInterval(timer);
    };
  }, [inFlight]);

  return (
    <div className="space-y-2">
      {state.kind === 'loading' ? (
        <p className="text-sm text-slate-600">Loading deletion status…</p>
      ) : null}
      {state.kind === 'error' ? (
        <p role="status" className="text-sm text-slate-600">
          The deletion status could not be loaded right now.
        </p>
      ) : null}
      {request ? <DeletionSteps request={request} /> : null}
      {state.kind !== 'loading' ? (
        <button
          type="button"
          className="rounded-md bg-card px-3 py-1 text-sm text-slate-700 ring-1 ring-slate-300 ring-inset hover:bg-white/5"
          onClick={() => {
            setState((current) => (current.kind === 'ready' ? current : { kind: 'loading' }));
            setReload((count) => Math.max(count, 0) + 1);
          }}
        >
          Refresh status
        </button>
      ) : null}
    </div>
  );
}
