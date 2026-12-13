import { useEffect, useState } from 'react';

import { ApiError, fetchHealth, type HealthResponse } from '../lib/apiClient.ts';

type HealthState =
  | { kind: 'loading' }
  | { kind: 'healthy'; data: HealthResponse }
  | { kind: 'error'; message: string; code: string; requestId: string | null };

export function HealthStatus() {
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

  if (state.kind === 'loading') {
    return (
      <div role="status" aria-live="polite" className="flex items-center gap-2 text-slate-600">
        <span className="h-2.5 w-2.5 animate-pulse rounded-full bg-slate-400" aria-hidden="true" />
        Checking backend health…
      </div>
    );
  }

  if (state.kind === 'healthy') {
    return (
      <div role="status" aria-live="polite" className="flex items-center gap-2 text-emerald-700">
        <span className="h-2.5 w-2.5 rounded-full bg-emerald-500" aria-hidden="true" />
        <span>
          Backend healthy · database {state.data.database} · environment{' '}
          <span className="font-mono">{state.data.environment}</span>
        </span>
      </div>
    );
  }

  return (
    <div role="alert" className="flex flex-col gap-1 text-rose-700">
      <span className="flex items-center gap-2">
        <span className="h-2.5 w-2.5 rounded-full bg-rose-500" aria-hidden="true" />
        Backend unavailable: {state.message}
      </span>
      <span className="font-mono text-xs text-rose-600">
        {state.code}
        {state.requestId ? ` · request ${state.requestId}` : ''}
      </span>
    </div>
  );
}
