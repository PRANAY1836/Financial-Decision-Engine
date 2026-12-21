import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AuthProvider } from '../auth/AuthProvider.tsx';
import type { DeletionRequest } from '../lib/apiClient.ts';
import { fakeAuthGateway, TEST_SESSION } from '../test/fakeAuthGateway.ts';
import {
  deletionRequest,
  envelope,
  jsonResponse,
  sentJson,
  type FetchFn,
} from '../test/fixtures.ts';
import { AccountPanel } from './AccountPanel.tsx';
import { SessionNotice } from './SessionNotice.tsx';

const URL_DELETION = 'http://localhost:8000/api/v1/me/deletion';

/** GET answers with `current`; POST answers with `post` (and then becomes `current`). */
function serveDeletion(
  current: DeletionRequest | null,
  post: { status: number; body: unknown } = {
    status: 202,
    body: { deletion_request: deletionRequest() },
  },
) {
  let latest = current;
  const fetchMock = vi.fn<FetchFn>((_url, init) => {
    if (init.method === 'POST') {
      if (post.status === 202) {
        latest = (post.body as { deletion_request: DeletionRequest }).deletion_request;
      }
      return Promise.resolve(jsonResponse(post.status, post.body));
    }
    return Promise.resolve(jsonResponse(200, { deletion_request: latest }));
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

function renderPanel() {
  render(
    <AuthProvider gateway={fakeAuthGateway(TEST_SESSION).gateway}>
      <AccountPanel accessToken={TEST_SESSION.accessToken} />
    </AuthProvider>,
  );
}

function posts(fetchMock: ReturnType<typeof serveDeletion>) {
  return fetchMock.mock.calls.filter(([, init]) => init.method === 'POST');
}

describe('AccountPanel', () => {
  beforeEach(() => {
    vi.stubEnv('VITE_API_BASE_URL', 'http://localhost:8000');
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('explains the consequences and requires typing DELETE exactly', async () => {
    const fetchMock = serveDeletion(null);
    renderPanel();
    expect(await screen.findByRole('heading', { name: 'Delete account' })).toBeInTheDocument();
    expect(
      screen.getByText(/permanently deletes your account and all of its financial data/i),
    ).toBeInTheDocument();
    expect(screen.getByText(/cannot be\s+undone/i)).toBeInTheDocument();

    const button = screen.getByRole('button', { name: 'Permanently delete my account' });
    const input = screen.getByRole('textbox', { name: /type delete to confirm/i });
    expect(button).toBeDisabled();
    for (const text of ['delete', 'DELETE ', 'Delete', 'DELET']) {
      fireEvent.change(input, { target: { value: text } });
      expect(button).toBeDisabled();
    }
    fireEvent.submit(button.closest('form') as HTMLFormElement);
    expect(posts(fetchMock)).toHaveLength(0);

    fireEvent.change(input, { target: { value: 'DELETE' } });
    expect(button).toBeEnabled();
  });

  it('requests deletion and then shows the live status', async () => {
    const fetchMock = serveDeletion(null);
    renderPanel();
    const input = await screen.findByRole('textbox', { name: /type delete to confirm/i });
    fireEvent.change(input, { target: { value: 'DELETE' } });
    fireEvent.click(screen.getByRole('button', { name: 'Permanently delete my account' }));

    const status = await screen.findByTestId('deletion-status');
    expect(status.dataset.status).toBe('PENDING_AUTH_DELETION');
    expect(screen.getByText('Deletion requested')).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Delete account' })).not.toBeInTheDocument();
    expect(posts(fetchMock)).toHaveLength(1);
    const [url, init] = posts(fetchMock)[0] ?? [];
    expect(url).toBe(URL_DELETION);
    expect(sentJson(init)).toEqual({ confirm_phrase: 'DELETE' });
    expect(screen.getByRole('button', { name: 'Sign out' })).toBeInTheDocument();
  });

  it('shows the status when deletion was already requested elsewhere (409)', async () => {
    serveDeletion(null, {
      status: 409,
      body: envelope('DELETION_ALREADY_REQUESTED', 'Already requested'),
    });
    renderPanel();
    fireEvent.change(await screen.findByRole('textbox', { name: /type delete to confirm/i }), {
      target: { value: 'DELETE' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Permanently delete my account' }));
    expect(await screen.findByRole('heading', { name: 'Account deletion' })).toBeInTheDocument();
    // The status card loads the latest request itself (still null in this fake).
    expect(await screen.findByRole('button', { name: 'Refresh status' })).toBeInTheDocument();
  });

  it('keeps the form and shows other errors inline', async () => {
    serveDeletion(null, { status: 500, body: envelope('INTERNAL_ERROR', 'Boom') });
    renderPanel();
    fireEvent.change(await screen.findByRole('textbox', { name: /type delete to confirm/i }), {
      target: { value: 'DELETE' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Permanently delete my account' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('INTERNAL_ERROR');
    expect(screen.getByRole('button', { name: 'Permanently delete my account' })).toBeEnabled();
  });

  it.each([
    ['PENDING_AUTH_DELETION', 'Deletion requested', {}],
    ['AUTH_DELETED', 'Deleting your data', { auth_deleted_at: '2026-12-21T10:01:00Z' }],
    [
      'FAILED',
      'Deletion paused',
      { failed_at: '2026-12-21T10:01:00Z', failure_stage: 'AUTH_DELETE' as const },
    ],
    [
      'COMPLETED',
      'Account deleted',
      { auth_deleted_at: '2026-12-21T10:01:00Z', completed_at: '2026-12-21T10:02:00Z' },
    ],
  ] as const)('shows an existing %s request instead of the form', async (status, label, extra) => {
    serveDeletion(deletionRequest({ status, ...extra }));
    renderPanel();
    const card = await screen.findByTestId('deletion-status');
    expect(card.dataset.status).toBe(status);
    expect(screen.getByText(label)).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Delete account' })).not.toBeInTheDocument();
  });

  it('marks finished steps', async () => {
    serveDeletion(
      deletionRequest({ status: 'AUTH_DELETED', auth_deleted_at: '2026-12-21T10:01:00Z' }),
    );
    renderPanel();
    await screen.findByTestId('deletion-status');
    expect(screen.getAllByText('(done)')).toHaveLength(2);
    expect(screen.getAllByText('(pending)')).toHaveLength(1);
  });

  it('asks to sign in again on 401', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn<FetchFn>(() => Promise.resolve(jsonResponse(401, envelope('UNAUTHORIZED', 'x')))),
    );
    renderPanel();
    expect(await screen.findByText(/your session has expired/i)).toBeInTheDocument();
  });
});

describe('SessionNotice lockout', () => {
  beforeEach(() => {
    vi.stubEnv('VITE_API_BASE_URL', 'http://localhost:8000');
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('shows the live deletion status under the lockout notice', async () => {
    const fetchMock = serveDeletion(
      deletionRequest({ status: 'AUTH_DELETED', auth_deleted_at: '2026-12-21T10:01:00Z' }),
    );
    render(
      <AuthProvider gateway={fakeAuthGateway(TEST_SESSION).gateway}>
        <SessionNotice problem="locked" />
      </AuthProvider>,
    );
    expect(screen.getByText('Account deletion in progress')).toBeInTheDocument();
    const card = await screen.findByTestId('deletion-status');
    expect(card.dataset.status).toBe('AUTH_DELETED');
    fireEvent.click(screen.getByRole('button', { name: 'Refresh status' }));
    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledTimes(2);
    });
    expect(fetchMock.mock.calls[1]?.[0]).toBe(URL_DELETION);
  });

  it('still shows the notice when the status cannot be loaded', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn<FetchFn>(() => Promise.resolve(jsonResponse(500, envelope('INTERNAL_ERROR', 'x')))),
    );
    render(
      <AuthProvider gateway={fakeAuthGateway(TEST_SESSION).gateway}>
        <SessionNotice problem="locked" />
      </AuthProvider>,
    );
    expect(screen.getByText('Account deletion in progress')).toBeInTheDocument();
    expect(
      await screen.findByText('The deletion status could not be loaded right now.'),
    ).toBeInTheDocument();
  });
});
