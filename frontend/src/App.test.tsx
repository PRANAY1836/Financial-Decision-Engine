import { fireEvent, render, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import App from './App.tsx';
import { fakeAuthGateway, TEST_SESSION } from './test/fakeAuthGateway.ts';
import { alertsResponse, auditEventsPage, stsResponse } from './test/fixtures.ts';

function jsonResponse(status: number, body: unknown, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', ...headers },
  });
}

describe('App shell', () => {
  beforeEach(() => {
    vi.stubEnv('VITE_API_BASE_URL', 'http://localhost:8000');
  });

  it('renders the title and tagline and shows loading first', () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => new Promise<Response>(() => undefined)),
    );
    render(<App />);

    expect(
      screen.getByRole('heading', { level: 1, name: 'Financial Decision Engine' }),
    ).toBeInTheDocument();
    expect(screen.getByText('Know before you spend')).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Checking backend health');
  });

  it('shows the healthy state from /api/v1/health', async () => {
    const fetchMock = vi.fn(() =>
      Promise.resolve(
        jsonResponse(200, {
          status: 'ok',
          database: 'connected',
          environment: 'local',
          request_id: 'abc-12345678',
        }),
      ),
    );
    vi.stubGlobal('fetch', fetchMock);
    render(<App />);

    // The guest pill is concise; the full status lives in its accessible name and tooltip.
    const pill = await screen.findByRole('status', {
      name: 'Backend healthy · database connected · local',
    });
    expect(pill).toHaveTextContent('Healthy · local');
    expect(pill).toHaveAttribute('title', 'Backend healthy · database connected · local');
    expect(fetchMock).toHaveBeenCalledWith(
      'http://localhost:8000/api/v1/health',
      expect.objectContaining({ method: 'GET' }),
    );
  });

  it('shows the error envelope message when the backend returns 503', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(
          jsonResponse(503, {
            error: {
              code: 'DATABASE_UNAVAILABLE',
              message: 'Database connectivity check failed.',
              details: null,
              request_id: 'req-503-0001',
            },
          }),
        ),
      ),
    );
    render(<App />);

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Database connectivity check failed.');
    expect(alert).toHaveTextContent('DATABASE_UNAVAILABLE');
    expect(alert).toHaveTextContent('req-503-0001');
  });

  it('shows a network error when the backend cannot be reached', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.reject(new TypeError('Failed to fetch'))),
    );
    render(<App />);

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('The API could not be reached.');
    expect(alert).toHaveTextContent('NETWORK_ERROR');
  });
});

// Sidebar order since the dark redesign: Decision, Money, Workspace groups.
const SIDEBAR_TAB_ORDER = [
  'Overview',
  'Simulator',
  'Alerts',
  'Accounts & Balances',
  'Transactions',
  'Budgets',
  'Recurring',
  'Savings',
  'Import CSV',
  'Categories',
  'Activity',
  'Profile',
  'Account & Privacy',
];

describe('App authentication shell', () => {
  beforeEach(() => {
    vi.stubEnv('VITE_API_BASE_URL', 'http://localhost:8000');
  });

  function routedFetch() {
    return vi.fn((url: string) =>
      Promise.resolve(
        url.endsWith('/health')
          ? jsonResponse(200, {
              status: 'ok',
              database: 'connected',
              environment: 'local',
              request_id: 'abc-12345678',
            })
          : url.includes('/sts')
            ? jsonResponse(200, stsResponse())
            : url.includes('/alerts')
            ? jsonResponse(200, alertsResponse())
            : url.includes('/audit-events')
            ? jsonResponse(200, auditEventsPage())
            : url.includes('/me/deletion')
            ? jsonResponse(200, { deletion_request: null })
            : url.includes('/accounts') ||
              url.includes('/categories') ||
              url.includes('/transactions') ||
              url.includes('/budgets') ||
              url.includes('/recurring-rules') ||
              url.includes('/occurrences') ||
              url.includes('/savings-goals') ||
              url.includes('/imports/csv') ||
              url.includes('/simulator/scenarios')
            ? jsonResponse(200, [])
            : jsonResponse(200, {
              user_id: TEST_SESSION.userId,
              display_name: null,
              timezone: 'Asia/Kolkata',
              currency_code: 'INR',
              safety_buffer_inr: '0.00',
              default_horizon_days: 30,
              default_income_certainty: 'CONFIRMED_ONLY',
              created_at: '2026-12-13T10:00:00Z',
              updated_at: '2026-12-13T10:00:00Z',
            }),
      ),
    );
  }

  it('explains that sign-in is not configured without Supabase settings', () => {
    vi.stubGlobal('fetch', routedFetch());
    render(<App authGateway={null} />);
    expect(screen.getByText(/Sign-in is not configured/)).toBeInTheDocument();
  });

  it('shows the sign-in form when signed out, keeping the health indicator', async () => {
    vi.stubGlobal('fetch', routedFetch());
    render(<App authGateway={fakeAuthGateway(null).gateway} />);
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument();
    expect(await screen.findByRole('status', { name: /^Backend healthy/ })).toBeInTheDocument();
  });

  it('shows the signed-in tabs, opens Overview first and switches tabs', async () => {
    const fetchMock = routedFetch();
    vi.stubGlobal('fetch', fetchMock);
    render(<App authGateway={fakeAuthGateway(TEST_SESSION).gateway} />);

    const overviewTab = await screen.findByRole('tab', { name: 'Overview' });
    expect(overviewTab).toHaveAttribute('aria-selected', 'true');
    // The first tab is a lazy chunk (Milestone 12): allow the dynamic import to settle
    // (slow when the whole suite runs in parallel, hence the generous timeouts).
    expect(await screen.findByTestId('sts-amount', {}, { timeout: 12000 })).toHaveTextContent(
      '₹22,400.00',
    );
    expect(fetchMock).toHaveBeenCalledWith(
      'http://localhost:8000/api/v1/sts',
      expect.objectContaining({ method: 'GET' }),
    );

    fireEvent.click(screen.getByRole('tab', { name: 'Accounts & Balances' }));
    const accountsTab = screen.getByRole('tab', { name: 'Accounts & Balances' });
    expect(accountsTab).toHaveAttribute('aria-selected', 'true');
    expect(await screen.findByRole('heading', { name: 'Accounts & Balances' })).toBeInTheDocument();
    expect(await screen.findByText(/No accounts yet/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('tab', { name: 'Categories' }));
    expect(screen.getByRole('tab', { name: 'Categories' })).toHaveAttribute('aria-selected', 'true');
    expect(await screen.findByRole('heading', { name: 'Categories' })).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith(
      'http://localhost:8000/api/v1/categories?include_archived=true',
      expect.objectContaining({ method: 'GET' }),
    );
  }, 20000);

  it('shows a loading status while a lazy tab chunk loads', async () => {
    vi.stubGlobal('fetch', routedFetch());
    render(<App authGateway={fakeAuthGateway(TEST_SESSION).gateway} />);

    await screen.findByRole('tab', { name: 'Overview' });
    fireEvent.click(screen.getByRole('tab', { name: 'Profile' }));
    expect(screen.getByText('Loading…')).toBeInTheDocument();
    expect(await screen.findByRole('heading', { name: /profile/i })).toBeInTheDocument();
  });

  it('opens the quick-add expense dialog from the top bar and closes it with Escape', async () => {
    vi.stubGlobal('fetch', routedFetch());
    render(<App authGateway={fakeAuthGateway(TEST_SESSION).gateway} />);

    fireEvent.click(await screen.findByRole('button', { name: /Log Expense/ }));
    const dialog = await screen.findByRole('dialog', { name: 'Log expense' });
    expect(dialog).toBeInTheDocument();
    // routedFetch lists no accounts, so the dialog guides to the next step.
    fireEvent.click(await screen.findByRole('button', { name: 'Add your first account' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Accounts & Balances' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
  });

  it('keeps the health pill, email and Sign out in the sidebar footer', async () => {
    vi.stubGlobal('fetch', routedFetch());
    render(<App authGateway={fakeAuthGateway(TEST_SESSION).gateway} />);

    const sidebar = await screen.findByRole('complementary', { name: 'Sidebar' });
    expect(await within(sidebar).findByRole('status', { name: /^Backend healthy · database/ })).toHaveTextContent(
      /^Healthy ·/,
    );
    expect(within(sidebar).getByRole('button', { name: 'Sign out' })).toBeInTheDocument();
    expect(screen.queryByText('System status')).not.toBeInTheDocument();
  });

  it('defaults to light mode and toggles dark mode, persisting the choice', async () => {
    vi.stubGlobal('fetch', routedFetch());
    render(<App authGateway={fakeAuthGateway(TEST_SESSION).gateway} />);

    expect(document.documentElement).not.toHaveClass('dark');
    await screen.findByRole('tab', { name: 'Overview' });
    fireEvent.click(screen.getByRole('button', { name: 'Switch to dark mode' }));
    expect(document.documentElement).toHaveClass('dark');
    expect(localStorage.getItem('fde-theme')).toBe('dark');

    fireEvent.click(screen.getByRole('button', { name: 'Switch to light mode' }));
    expect(document.documentElement).not.toHaveClass('dark');
    expect(localStorage.getItem('fde-theme')).toBe('light');
  });

  it('keeps Overview first and opens the Simulator second', async () => {
    const fetchMock = routedFetch();
    vi.stubGlobal('fetch', fetchMock);
    render(<App authGateway={fakeAuthGateway(TEST_SESSION).gateway} />);

    const tabs = await screen.findAllByRole('tab');
    expect(tabs.slice(0, 2).map((tab) => tab.textContent)).toEqual(['Overview', 'Simulator']);
    expect(tabs[0]).toHaveAttribute('aria-selected', 'true');
    fireEvent.click(screen.getByRole('tab', { name: 'Simulator' }));
    expect(screen.getByRole('tab', { name: 'Simulator' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
    expect(
      await screen.findByRole('heading', { name: 'Purchase Impact Simulator' }),
    ).toBeInTheDocument();
    expect(await screen.findByText('No saved scenarios yet.')).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith(
      'http://localhost:8000/api/v1/simulator/scenarios',
      expect.objectContaining({ method: 'GET' }),
    );
  });

  it('opens Alerts third, after Overview and the Simulator', async () => {
    const fetchMock = routedFetch();
    vi.stubGlobal('fetch', fetchMock);
    render(<App authGateway={fakeAuthGateway(TEST_SESSION).gateway} />);

    const tabs = await screen.findAllByRole('tab');
    expect(tabs.slice(0, 3).map((tab) => tab.textContent)).toEqual([
      'Overview',
      'Simulator',
      'Alerts',
    ]);
    fireEvent.click(screen.getByRole('tab', { name: 'Alerts' }));
    expect(screen.getByRole('tab', { name: 'Alerts' })).toHaveAttribute('aria-selected', 'true');
    expect(await screen.findByRole('heading', { name: 'Alerts' })).toBeInTheDocument();
    expect(
      await screen.findByRole('heading', { name: 'Cash shortfall projected' }),
    ).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith(
      'http://localhost:8000/api/v1/alerts',
      expect.objectContaining({ method: 'GET' }),
    );
  });

  it('lists the sidebar tabs in three groups and opens Activity from Workspace', async () => {
    const fetchMock = routedFetch();
    vi.stubGlobal('fetch', fetchMock);
    render(<App authGateway={fakeAuthGateway(TEST_SESSION).gateway} />);

    const tabs = await screen.findAllByRole('tab');
    expect(tabs.map((tab) => tab.textContent)).toEqual(SIDEBAR_TAB_ORDER);
    expect(screen.getByRole('tablist', { name: 'Decision' })).toBeInTheDocument();
    expect(screen.getByRole('tablist', { name: 'Money' })).toBeInTheDocument();
    expect(screen.getByRole('tablist', { name: 'Workspace' })).toBeInTheDocument();
    expect(tabs[0]).toHaveAttribute('aria-selected', 'true');
    fireEvent.click(screen.getByRole('tab', { name: 'Activity' }));
    expect(screen.getByRole('tab', { name: 'Activity' })).toHaveAttribute('aria-selected', 'true');
    expect(await screen.findByRole('heading', { name: 'Activity' })).toBeInTheDocument();
    expect(await screen.findAllByTestId('activity-event')).toHaveLength(3);
    expect(fetchMock).toHaveBeenCalledWith(
      'http://localhost:8000/api/v1/audit-events?limit=25&offset=0',
      expect.objectContaining({ method: 'GET' }),
    );
  });

  it('opens Account & Privacy from Workspace with the delete-account form', async () => {
    const fetchMock = routedFetch();
    vi.stubGlobal('fetch', fetchMock);
    render(<App authGateway={fakeAuthGateway(TEST_SESSION).gateway} />);

    const tabs = await screen.findAllByRole('tab');
    expect(tabs.map((tab) => tab.textContent)).toEqual(SIDEBAR_TAB_ORDER);
    expect(tabs[0]).toHaveAttribute('aria-selected', 'true');
    fireEvent.click(screen.getByRole('tab', { name: 'Account & Privacy' }));
    expect(await screen.findByRole('heading', { name: 'Account & Privacy' })).toBeInTheDocument();
    expect(await screen.findByRole('heading', { name: 'Delete account' })).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith(
      'http://localhost:8000/api/v1/me/deletion',
      expect.objectContaining({ method: 'GET' }),
    );
  });

  it('opens the Savings and Import CSV tabs', async () => {
    const fetchMock = routedFetch();
    vi.stubGlobal('fetch', fetchMock);
    render(<App authGateway={fakeAuthGateway(TEST_SESSION).gateway} />);

    fireEvent.click(await screen.findByRole('tab', { name: 'Savings' }));
    expect(await screen.findByRole('heading', { name: 'Savings' })).toBeInTheDocument();
    expect(await screen.findByText('No savings goals yet')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Create your first goal' })).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith(
      'http://localhost:8000/api/v1/savings-goals',
      expect.objectContaining({ method: 'GET' }),
    );

    fireEvent.click(screen.getByRole('tab', { name: 'Import CSV' }));
    expect(await screen.findByRole('heading', { name: 'Import CSV' })).toBeInTheDocument();
    expect(await screen.findByText('No imports yet.')).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith(
      'http://localhost:8000/api/v1/imports/csv',
      expect.objectContaining({ method: 'GET' }),
    );
  });

  it('opens the Transactions tab', async () => {
    const fetchMock = routedFetch();
    vi.stubGlobal('fetch', fetchMock);
    render(<App authGateway={fakeAuthGateway(TEST_SESSION).gateway} />);

    fireEvent.click(await screen.findByRole('tab', { name: 'Transactions' }));
    expect(screen.getByRole('tab', { name: 'Transactions' })).toHaveAttribute('aria-selected', 'true');
    expect(await screen.findByRole('heading', { name: 'Transactions' })).toBeInTheDocument();
    expect(await screen.findByText('No transactions yet')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Log your first expense' })).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith(
      'http://localhost:8000/api/v1/transactions?limit=100',
      expect.objectContaining({ method: 'GET' }),
    );
  });

  it('opens the Budgets and Recurring tabs', async () => {
    const fetchMock = routedFetch();
    vi.stubGlobal('fetch', fetchMock);
    render(<App authGateway={fakeAuthGateway(TEST_SESSION).gateway} />);

    fireEvent.click(await screen.findByRole('tab', { name: 'Budgets' }));
    expect(screen.getByRole('tab', { name: 'Budgets' })).toHaveAttribute('aria-selected', 'true');
    expect(await screen.findByRole('heading', { name: 'Budgets' })).toBeInTheDocument();
    expect(await screen.findByText(/No limits set for/)).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringMatching(/\/api\/v1\/budgets\?month=\d{4}-\d{2}$/),
      expect.objectContaining({ method: 'GET' }),
    );

    fireEvent.click(screen.getByRole('tab', { name: 'Recurring' }));
    expect(await screen.findByRole('heading', { name: 'Recurring & Upcoming' })).toBeInTheDocument();
    expect(await screen.findByText('No recurring rules yet')).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: 'Add your first account' }).length).toBeGreaterThan(0);
    expect(await screen.findByText(/Nothing pending in the next 60 days/)).toBeInTheDocument();
  });

  it('shows the profile panel and signs out when signed in', async () => {
    vi.stubGlobal('fetch', routedFetch());
    const fake = fakeAuthGateway(TEST_SESSION);
    render(<App authGateway={fake.gateway} />);

    fireEvent.click(await screen.findByRole('tab', { name: 'Profile' }));
    expect(await screen.findByRole('heading', { name: 'Profile & Defaults' })).toBeInTheDocument();
    expect(screen.getByText(TEST_SESSION.email ?? '')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Sign out' }));
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument();
    expect(fake.gateway.signOut).toHaveBeenCalledTimes(1);
  });
});
