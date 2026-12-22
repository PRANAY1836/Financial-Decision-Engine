import { useEffect, useState } from 'react';

import { ApiError, fetchHealth, type HealthResponse } from '../lib/apiClient.ts';

type HealthState =
  | { kind: 'loading' }
  | { kind: 'healthy'; data: HealthResponse }
  | { kind: 'error'; message: string; code: string; requestId: string | null };

export function HealthStatus({ compact = false }: { compact?: boolean }) {
  const [state, setState] = useState<HealthState>({ kind: 'loading' });

  useEffect(() => {
    const controller = new AbortController();
    fetchHealth(controller.signal)
      .then((data) => {
        setState({ kind: 'healthy', data });
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted) {
          return;
        }
        if (error instanceof ApiError) {
          setState({
            kind: 'error',
            message: error.message,
            code: error.code,
            requestId: error.requestId,
          });
        } else {
          setState({ kind: 'error', message: 'Unexpected error.', code: 'UNKNOWN', requestId: null });
        }
      });
    return () => {
      controller.abort();
    };
  }, []);

  const pill = compact
    ? 'inline-flex max-w-full flex-wrap items-center gap-x-2 rounded-full border px-3 py-1 text-xs'
    : 'flex items-center gap-2';

  if (state.kind === 'loading') {
    return (
      <div
        role="status"
        aria-live="polite"
        className={`${pill} ${compact ? 'border-line bg-inset' : ''} text-slate-600`}
      >
        <span className="h-2.5 w-2.5 animate-pulse rounded-full bg-slate-400" aria-hidden="true" />
        Checking backend health…
      </div>
    );
  }

  if (state.kind === 'healthy') {
    return (
      <div
        role="status"
        aria-live="polite"
        className={`${pill} ${compact ? 'border-emerald-500/30 bg-emerald-500/10' : ''} text-emerald-400`}
      >
        <span className="h-2.5 w-2.5 rounded-full bg-emerald-500" aria-hidden="true" />
        <span>
          Backend healthy · database {state.data.database}
          {compact ? ' · ' : ' · environment '}
          <span className="font-mono">{state.data.environment}</span>
        </span>
      </div>
    );
  }

  return (
    <div
      role="alert"
      className={`flex flex-col gap-1 text-rose-400 ${compact ? 'rounded-xl border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs' : ''}`}
    >
      <span className="flex items-center gap-2">
        <span className="h-2.5 w-2.5 rounded-full bg-rose-500" aria-hidden="true" />
        Backend unavailable: {state.message}
      </span>
      <span className="font-mono text-xs text-rose-400">
        {state.code}
        {state.requestId ? ` · request ${state.requestId}` : ''}
      </span>
    </div>
  );
}
