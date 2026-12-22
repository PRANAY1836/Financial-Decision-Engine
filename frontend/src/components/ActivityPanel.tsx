import { useCallback, useEffect, useState } from 'react';

import {
  fetchAuditEvents,
  type AuditEvent,
  type AuditEventType,
  type AuditEventsPage,
} from '../lib/apiClient.ts';
import {
  describeApiError,
  sessionProblem,
  type DescribedError,
  type SessionProblem,
} from '../lib/apiErrors.ts';
import {
  EVENT_FILTER_OPTIONS,
  eventLabel,
  formatLocalTimestamp,
  formatUtcTimestamp,
  metadataSummary,
} from '../lib/activityView.ts';
import { SkeletonCard } from './ui.tsx';
import { InlineError, SessionNotice } from './SessionNotice.tsx';

export const ACTIVITY_PAGE_SIZE = 25;

type LoadState =
  | { kind: 'loading' }
  | { kind: 'ready'; page: AuditEventsPage }
  | { kind: 'error'; error: DescribedError };

interface ActivityQuery {
  eventType: AuditEventType | null;
  offset: number;
}

function EventRow({ event }: { event: AuditEvent }) {
  const facts = metadataSummary(event);
  return (
    <li
      className="rounded-xl border border-line bg-card p-4 shadow-sm"
      data-testid="activity-event"
      data-event-type={event.event_type}
    >
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <p className="font-medium text-slate-900">{eventLabel(event.event_type)}</p>
        <time
          dateTime={event.created_at}
          title={formatUtcTimestamp(event.created_at)}
          className="text-xs text-slate-500"
        >
          {formatLocalTimestamp(event.created_at)}
        </time>
      </div>
      <p className="mt-0.5 text-xs text-slate-500">
        {formatUtcTimestamp(event.created_at)}
        {event.idempotency_key ? ' · safe retry' : ''}
      </p>
      {facts.length > 0 ? (
        <dl className="mt-3 flex flex-wrap gap-x-5 gap-y-1 text-sm">
          {facts.map((fact) => (
            <div key={fact.key} className="flex gap-1.5">
              <dt className="text-slate-500">{fact.label}</dt>
              <dd className="font-medium text-slate-800 tabular-nums">{fact.value}</dd>
            </div>
          ))}
        </dl>
      ) : null}
    </li>
  );
}

export function ActivityPanel({ accessToken }: { accessToken: string }) {
  const [query, setQuery] = useState<ActivityQuery>({ eventType: null, offset: 0 });
  const [reload, setReload] = useState(0);
  const [state, setState] = useState<LoadState>({ kind: 'loading' });
  const [problem, setProblem] = useState<SessionProblem>(null);

  const handleSessionProblem = useCallback((caught: unknown): boolean => {
    const found = sessionProblem(caught);
    if (found) {
      setProblem(found);
      return true;
    }
    return false;
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    fetchAuditEvents(
      accessToken,
      {
        ...(query.eventType ? { eventType: query.eventType } : {}),
        limit: ACTIVITY_PAGE_SIZE,
        offset: query.offset,
      },
      controller.signal,
    )
      .then((page) => {
        setState({ kind: 'ready', page });
      })
      .catch((caught: unknown) => {
        if (!controller.signal.aborted && !handleSessionProblem(caught)) {
          setState({ kind: 'error', error: describeApiError(caught) });
        }
      });
    return () => {
      controller.abort();
    };
  }, [accessToken, query, reload, handleSessionProblem]);

  /** Every change starts a new load: the list is replaced by the loading line until it lands. */
  const load = (next: (current: ActivityQuery) => ActivityQuery) => {
    setState({ kind: 'loading' });
    setQuery(next);
  };

  if (problem) {
    return <SessionNotice problem={problem} />;
  }

  const page = state.kind === 'ready' ? state.page : null;
  const first = page && page.items.length > 0 ? page.offset + 1 : 0;
  const last = page ? page.offset + page.items.length : 0;
  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-lg font-semibold">Activity</h2>
        <p className="mt-1 text-sm text-slate-600">
          A permanent, read-only record of the changes you made: newest first. It keeps amounts,
          dates and counts, never notes, titles or imported file contents.
        </p>
      </div>
      <div className="flex flex-wrap items-end gap-3">
        <label className="flex flex-col gap-1 text-sm">
          <span className="font-medium text-slate-700">Event</span>
          <select
            className="rounded-md border border-slate-300 bg-card px-2 py-1.5 text-sm"
            value={query.eventType ?? ''}
            onChange={(change) => {
              const value = change.target.value;
              const match = EVENT_FILTER_OPTIONS.find((option) => option.value === value);
              load(() => ({ eventType: match ? match.value : null, offset: 0 }));
            }}
          >
            <option value="">All events</option>
            {EVENT_FILTER_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </label>
        <button
          type="button"
          className="rounded-md bg-card px-3 py-1.5 text-sm font-medium text-slate-700 ring-1 ring-slate-300 ring-inset hover:bg-white/5"
          disabled={state.kind === 'loading'}
          onClick={() => {
            setState({ kind: 'loading' });
            setReload((count) => count + 1);
          }}
        >
          Refresh
        </button>
      </div>
      {state.kind === 'loading' ? (
        <SkeletonCard label="Loading activity…" lines={3} />
      ) : null}
      {state.kind === 'error' ? <InlineError error={state.error} /> : null}
      {page ? (
        <>
          <p className="text-xs text-slate-500" data-testid="activity-scope">
            {page.total_count === 0
              ? 'No activity yet.'
              : `Showing ${String(first)}–${String(last)} of ${String(page.total_count)} ${
                  page.total_count === 1 ? 'event' : 'events'
                }`}
          </p>
          {page.items.length > 0 ? (
            <ol className="space-y-3">
              {page.items.map((event) => (
                <EventRow key={event.id} event={event} />
              ))}
            </ol>
          ) : null}
          {page.total_count > ACTIVITY_PAGE_SIZE ? (
            <div className="flex gap-2">
              <button
                type="button"
                className="rounded-md bg-card px-3 py-1.5 text-sm ring-1 ring-slate-300 ring-inset hover:bg-white/5 disabled:opacity-50"
                disabled={page.offset === 0}
                onClick={() => {
                  load((current) => ({
                    ...current,
                    offset: Math.max(0, current.offset - ACTIVITY_PAGE_SIZE),
                  }));
                }}
              >
                Newer
              </button>
              <button
                type="button"
                className="rounded-md bg-card px-3 py-1.5 text-sm ring-1 ring-slate-300 ring-inset hover:bg-white/5 disabled:opacity-50"
                disabled={last >= page.total_count}
                onClick={() => {
                  load((current) => ({
                    ...current,
                    offset: current.offset + ACTIVITY_PAGE_SIZE,
                  }));
                }}
              >
                Older
              </button>
            </div>
          ) : null}
        </>
      ) : null}
    </div>
  );
}
