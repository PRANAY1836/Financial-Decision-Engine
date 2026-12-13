import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AuthProvider } from '../auth/AuthProvider.tsx';
import type { Profile } from '../lib/apiClient.ts';
import { fakeAuthGateway, TEST_SESSION } from '../test/fakeAuthGateway.ts';
import { ProfilePanel } from './ProfilePanel.tsx';

const PROFILE: Profile = {
  user_id: TEST_SESSION.userId,
  display_name: 'Asha',
  timezone: 'Asia/Kolkata',
  currency_code: 'INR',
  safety_buffer_inr: '1500.00',
  default_horizon_days: 30,
  default_income_certainty: 'CONFIRMED_ONLY',
  created_at: '2026-12-13T10:00:00Z',
  updated_at: '2026-12-13T10:00:00Z',
};

type FetchFn = (url: string, init: RequestInit) => Promise<Response>;

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

function renderPanel(fake = fakeAuthGateway(TEST_SESSION)) {
  render(
    <AuthProvider gateway={fake.gateway}>
      <ProfilePanel accessToken={TEST_SESSION.accessToken} />
    </AuthProvider>,
  );
  return fake;
}

describe('ProfilePanel', () => {
  beforeEach(() => {
    vi.stubEnv('VITE_API_BASE_URL', 'http://localhost:8000');
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('loads the profile with the Bearer token and shows the defaults', async () => {
    const fetchMock = vi.fn<FetchFn>(() => Promise.resolve(jsonResponse(200, PROFILE)));
    vi.stubGlobal('fetch', fetchMock);
    renderPanel();

    expect(await screen.findByRole('heading', { name: 'Profile & Defaults' })).toBeInTheDocument();
    expect(screen.getByLabelText('Display name')).toHaveValue('Asha');
    expect(screen.getByLabelText('Safety buffer (₹ INR)')).toHaveValue('1500.00');
    expect(screen.getByLabelText('Default horizon (days)')).toHaveValue(30);
    expect(screen.getByLabelText('Timezone')).toHaveValue('Asia/Kolkata');
    expect(screen.getByLabelText('Income certainty')).toHaveValue('CONFIRMED_ONLY');
    expect(screen.getByText(/₹1,500\.00/)).toBeInTheDocument();
    const [, init] = fetchMock.mock.calls[0] ?? [];
    expect(init?.headers).toMatchObject({ Authorization: `Bearer ${TEST_SESSION.accessToken}` });
  });

  it('saves only changed fields as decimal strings and shows the saved profile', async () => {
    const saved = {
      ...PROFILE,
      safety_buffer_inr: '2500.50',
      default_income_certainty: 'INCLUDE_ESTIMATED',
    };
    const fetchMock = vi.fn((_url: string, init: RequestInit) =>
      Promise.resolve(jsonResponse(200, init.method === 'PATCH' ? saved : PROFILE)),
    );
    vi.stubGlobal('fetch', fetchMock);
    renderPanel();

    const buffer = await screen.findByLabelText('Safety buffer (₹ INR)');
    fireEvent.change(buffer, { target: { value: '2500.5' } });
    fireEvent.change(screen.getByLabelText('Income certainty'), {
      target: { value: 'INCLUDE_ESTIMATED' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    expect(await screen.findByText('Profile saved.')).toBeInTheDocument();
    const patch = fetchMock.mock.calls.find(([, init]) => init.method === 'PATCH');
    expect(patch?.[1].body).toBe(
      '{"safety_buffer_inr":"2500.50","default_income_certainty":"INCLUDE_ESTIMATED"}',
    );
    expect(patch?.[1].headers).toMatchObject({
      Authorization: `Bearer ${TEST_SESSION.accessToken}`,
    });
    expect(screen.getByLabelText('Safety buffer (₹ INR)')).toHaveValue('2500.50');
  });

  it('blocks invalid input before calling the API', async () => {
    const fetchMock = vi.fn<FetchFn>(() => Promise.resolve(jsonResponse(200, PROFILE)));
    vi.stubGlobal('fetch', fetchMock);
    renderPanel();

    fireEvent.change(await screen.findByLabelText('Safety buffer (₹ INR)'), {
      target: { value: '10.999' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    expect(await screen.findByText(/at most 2 decimal places/)).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(1); // only the initial GET
  });

  it('shows the deletion lockout on 403 ACCOUNT_DELETION_IN_PROGRESS', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(
          jsonResponse(403, {
            error: {
              code: 'ACCOUNT_DELETION_IN_PROGRESS',
              message: 'Account deletion is in progress; this account can no longer be used.',
              details: null,
              request_id: 'req-403',
            },
          }),
        ),
      ),
    );
    renderPanel();

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Account deletion in progress');
    expect(alert).toHaveTextContent('ACCOUNT_DELETION_IN_PROGRESS');
    expect(screen.queryByRole('button', { name: 'Save changes' })).not.toBeInTheDocument();
  });

  it('asks the user to sign in again on 401 and signs out', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(
          jsonResponse(401, {
            error: {
              code: 'UNAUTHORIZED',
              message: 'Authentication required.',
              details: null,
              request_id: 'req-401',
            },
          }),
        ),
      ),
    );
    const fake = renderPanel();

    expect(await screen.findByRole('alert')).toHaveTextContent('Please sign in again');
    fireEvent.click(screen.getByRole('button', { name: 'Sign in again' }));
    await waitFor(() => {
      expect(fake.gateway.signOut).toHaveBeenCalledTimes(1);
    });
  });
});
