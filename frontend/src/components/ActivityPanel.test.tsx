import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AuthProvider } from '../auth/AuthProvider.tsx';
import type { AuditEvent } from '../lib/apiClient.ts';
import { fakeAuthGateway, TEST_SESSION } from '../test/fakeAuthGateway.ts';
import {
  auditEvent,
  auditEventsPage,
  envelope,
  jsonResponse,
  type FetchFn,
} from '../test/fixtures.ts';
import { ACTIVITY_PAGE_SIZE, ActivityPanel } from './ActivityPanel.tsx';

const BASE = 'http://localhost:8000/api/v1';

/** Behaves like the server: filters by event_type and pages with limit/offset. */
function serveEvents(all: AuditEvent[]) {
  const fetchMock = vi.fn<FetchFn>((url) => {
    const query = new URL(url).searchParams;
    const type = query.get('event_type');
    const limit = Number(query.get('limit') ?? '50');
    const offset = Number(query.get('offset') ?? '0');
    const matching = all.filter((event) => !type || event.event_type === type);
    return Promise.resolve(
      jsonResponse(200, {
        items: matching.slice(offset, offset + limit),
        total_count: matching.length,
        limit,
        offset,
      }),
    );
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

function renderPanel() {
  render(
    <AuthProvider gateway={fakeAuthGateway(TEST_SESSION).gateway}>
      <ActivityPanel accessToken={TEST_SESSION.accessToken} />
    </AuthProvider>,
  );
}

describe('ActivityPanel', () => {
  beforeEach(() => {
    vi.stubEnv('VITE_API_BASE_URL', 'http://localhost:8000');
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('lists recent events newest first with formatted facts and timestamps', async () => {
    const fetchMock = serveEvents(auditEventsPage().items);
    renderPanel();
    const rows = await screen.findAllByTestId('activity-event');
    expect(rows.map((row) => row.dataset.eventType)).toEqual([
      'csv_import.committed',
      'transaction.voided',
      'transaction.created',
    ]);
    expect(fetchMock.mock.calls[0]?.[0]).toBe(`${BASE}/audit-events?limit=25&offset=0`);
    expect(screen.getByTestId('activity-scope')).toHaveTextContent('Showing 1–3 of 3 events');

    const created = rows[2];
    if (!created) throw new Error('missing row');
    expect(within(created).getByText('Transaction added')).toBeInTheDocument();
    expect(within(created).getByText('₹1,250.50')).toBeInTheDocument();
    expect(within(created).getByText('14 Mar 2026')).toBeInTheDocument();
    expect(created).toHaveTextContent('15 Mar 2026, 06:00:05 UTC');
    expect(created).toHaveTextContent('safe retry');
    const time = created.querySelector('time');
    expect(time?.getAttribute('dateTime')).toBe('2026-03-15T06:00:05.123456Z');
    expect(within(rows[1] as HTMLElement).getByText('Voided')).toBeInTheDocument();
    expect(rows[1]).not.toHaveTextContent('safe retry');
    expect(within(rows[0] as HTMLElement).getByText('Imported')).toBeInTheDocument();
  });

  it('filters by event type and resets to the first page', async () => {
    const fetchMock = serveEvents(auditEventsPage().items);
    renderPanel();
    await screen.findAllByTestId('activity-event');
    fireEvent.change(screen.getByLabelText('Event'), {
      target: { value: 'transaction.voided' },
    });
    await waitFor(() => {
      expect(screen.getAllByTestId('activity-event')).toHaveLength(1);
    });
    expect(fetchMock.mock.calls.at(-1)?.[0]).toBe(
      `${BASE}/audit-events?event_type=transaction.voided&limit=25&offset=0`,
    );
    expect(screen.getByTestId('activity-scope')).toHaveTextContent('Showing 1–1 of 1 event');

    fireEvent.change(screen.getByLabelText('Event'), { target: { value: '' } });
    await waitFor(() => {
      expect(screen.getAllByTestId('activity-event')).toHaveLength(3);
    });
  });

  it('pages through older events', async () => {
    const many = Array.from({ length: ACTIVITY_PAGE_SIZE + 3 }, (_, index) =>
      auditEvent({ id: `evt-${String(index)}` }),
    );
    const fetchMock = serveEvents(many);
    renderPanel();
    await screen.findAllByTestId('activity-event');
    expect(screen.getByRole('button', { name: 'Newer' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Older' }));
    await waitFor(() => {
      expect(screen.getAllByTestId('activity-event')).toHaveLength(3);
    });
    expect(fetchMock.mock.calls.at(-1)?.[0]).toBe(`${BASE}/audit-events?limit=25&offset=25`);
    expect(screen.getByTestId('activity-scope')).toHaveTextContent('Showing 26–28 of 28 events');
    expect(screen.getByRole('button', { name: 'Older' })).toBeDisabled();
  });

  it('says when there is no activity and refreshes on request', async () => {
    const fetchMock = serveEvents([]);
    renderPanel();
    expect(await screen.findByText('No activity yet.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledTimes(2);
    });
  });

  it('shows an inline error for a failed load', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn<FetchFn>(() => Promise.resolve(jsonResponse(500, envelope('INTERNAL_ERROR', 'Boom')))),
    );
    renderPanel();
    expect(await screen.findByText('Boom')).toBeInTheDocument();
  });

  it('replaces the panel when the account is being deleted', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn<FetchFn>(() =>
        Promise.resolve(jsonResponse(403, envelope('ACCOUNT_DELETION_IN_PROGRESS', 'locked'))),
      ),
    );
    renderPanel();
    await waitFor(() => {
      expect(screen.queryByRole('heading', { name: 'Activity' })).not.toBeInTheDocument();
    });
  });
});
