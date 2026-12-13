import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AuthProvider } from '../auth/AuthProvider.tsx';
import type { Account } from '../lib/apiClient.ts';
import { fakeAuthGateway, TEST_SESSION } from '../test/fakeAuthGateway.ts';
import {
  account,
  envelope,
  jsonResponse,
  sentJson,
  snapshot,
  type FetchFn,
} from '../test/fixtures.ts';
import { AccountsPanel } from './AccountsPanel.tsx';

const ACCOUNTS: Account[] = [
  account({ id: 'a-fresh', name: 'HDFC Savings', freshness_status: 'FRESH', snapshot_age_days: 1 }),
  account({
    id: 'a-warn',
    name: 'ICICI Current',
    account_type: 'BANK_CURRENT',
    freshness_status: 'WARNING',
    snapshot_age_days: 9,
    latest_snapshot: snapshot({
      id: 's-warn',
      balance_inr: '-2500.75',
      balance_basis: 'LEDGER',
      boundary_mode: 'START_OF_DAY',
      cutoff_rank: 1,
    }),
  }),
  account({ id: 'a-crit', name: 'Paytm', account_type: 'WALLET', freshness_status: 'CRITICAL', snapshot_age_days: 45 }),
  account({
    id: 'a-miss',
    name: 'Cash',
    account_type: 'CASH',
    freshness_status: 'MISSING',
    snapshot_age_days: null,
    latest_snapshot: null,
  }),
];

function renderPanel() {
  render(
    <AuthProvider gateway={fakeAuthGateway(TEST_SESSION).gateway}>
      <AccountsPanel accessToken={TEST_SESSION.accessToken} />
    </AuthProvider>,
  );
}

function routes(handler: (url: string, init: RequestInit) => Response | undefined) {
  const fetchMock = vi.fn<FetchFn>((url, init) =>
    Promise.resolve(handler(url, init) ?? jsonResponse(200, ACCOUNTS)),
  );
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

describe('AccountsPanel', () => {
  beforeEach(() => {
    vi.stubEnv('VITE_API_BASE_URL', 'http://localhost:8000');
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('lists accounts with formatted balances and freshness badges', async () => {
    const fetchMock = routes(() => undefined);
    renderPanel();

    const list = await screen.findByRole('list', { name: 'Accounts' });
    const fresh = within(list).getByRole('listitem', { name: 'HDFC Savings' });
    expect(within(fresh).getByText('₹1,25,000.50')).toBeInTheDocument();
    expect(within(fresh).getByText('Fresh')).toBeInTheDocument();
    expect(fresh).toHaveTextContent('Available balance · End of day · 2026-12-12 (Asia/Kolkata)');

    const warn = within(list).getByRole('listitem', { name: 'ICICI Current' });
    expect(within(warn).getByText('-₹2,500.75')).toBeInTheDocument();
    expect(within(warn).getByText('Stale · 7d+')).toBeInTheDocument();
    expect(warn).toHaveTextContent('Ledger balance · Start of day');

    const crit = within(list).getByRole('listitem', { name: 'Paytm' });
    expect(within(crit).getByText('Critical · 30d+')).toBeInTheDocument();

    const missing = within(list).getByRole('listitem', { name: 'Cash' });
    expect(within(missing).getByText('No snapshot')).toBeInTheDocument();
    expect(within(missing).getByTestId('latest-balance')).toHaveTextContent('—');

    const [url, init] = fetchMock.mock.calls[0] ?? [];
    expect(url).toBe('http://localhost:8000/api/v1/accounts');
    expect(init?.headers).toMatchObject({ Authorization: `Bearer ${TEST_SESSION.accessToken}` });
  });

  it('creates an account and reloads the list', async () => {
    const fetchMock = routes((_url, init) =>
      init.method === 'POST' ? jsonResponse(201, account({ id: 'new' })) : undefined,
    );
    renderPanel();
    await screen.findByRole('list', { name: 'Accounts' });

    fireEvent.change(screen.getByLabelText('Account name'), { target: { value: '  SBI Salary ' } });
    fireEvent.change(screen.getByLabelText('Account type'), { target: { value: 'BANK_SAVINGS' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add account' }));

    await waitFor(() => {
      expect(fetchMock.mock.calls.filter(([, i]) => i.method === 'POST')).toHaveLength(1);
    });
    const post = fetchMock.mock.calls.find(([, i]) => i.method === 'POST');
    expect(sentJson(post?.[1])).toEqual({
      name: 'SBI Salary',
      account_type: 'BANK_SAVINGS',
    });
    await waitFor(() => {
      expect(fetchMock.mock.calls.filter(([, i]) => i.method === 'GET')).toHaveLength(2);
    });
  });

  it('shows a name conflict without losing the form', async () => {
    routes((_url, init) =>
      init.method === 'POST'
        ? jsonResponse(409, envelope('ACCOUNT_NAME_CONFLICT', 'An active account with this name already exists.'))
        : undefined,
    );
    renderPanel();
    await screen.findByRole('list', { name: 'Accounts' });
    fireEvent.change(screen.getByLabelText('Account name'), { target: { value: 'cash' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add account' }));

    expect(await screen.findByText(/already have an active account with this name/)).toBeInTheDocument();
    expect(screen.getByText('(ACCOUNT_NAME_CONFLICT)')).toBeInTheDocument();
    expect(screen.getByLabelText('Account name')).toHaveValue('cash');
  });

  it('records an END_OF_DAY snapshot with a decimal string', async () => {
    const fetchMock = routes((url, init) =>
      init.method === 'POST' && url.endsWith('/snapshots')
        ? jsonResponse(201, snapshot({ id: 'new-snap' }))
        : undefined,
    );
    renderPanel();
    const fresh = await screen.findByRole('listitem', { name: 'HDFC Savings' });
    fireEvent.click(within(fresh).getByRole('button', { name: 'Record snapshot' }));

    const form = within(fresh).getByRole('form', { name: 'Record snapshot · HDFC Savings' });
    fireEvent.change(within(form).getByLabelText('Balance (₹ INR)'), { target: { value: '12500.5' } });
    fireEvent.change(within(form).getByLabelText('Date'), { target: { value: '2026-12-12' } });
    fireEvent.change(within(form).getByLabelText('Balance basis'), { target: { value: 'LEDGER' } });
    fireEvent.click(within(form).getByRole('button', { name: 'Save snapshot' }));

    expect(await screen.findByText('Snapshot recorded.')).toBeInTheDocument();
    const post = fetchMock.mock.calls.find(([u, i]) => i.method === 'POST' && u.endsWith('/snapshots'));
    expect(post?.[0]).toBe('http://localhost:8000/api/v1/accounts/a-fresh/snapshots');
    expect(sentJson(post?.[1])).toEqual({
      balance_inr: '12500.50',
      balance_basis: 'LEDGER',
      boundary_mode: 'END_OF_DAY',
      snapshot_date: '2026-12-12',
    });
  });

  it('shows SNAPSHOT_BOUNDARY_IN_FUTURE clearly and keeps the form open', async () => {
    routes((url, init) =>
      init.method === 'POST' && url.endsWith('/snapshots')
        ? jsonResponse(
            422,
            envelope('SNAPSHOT_BOUNDARY_IN_FUTURE', 'The snapshot boundary is more than 5 seconds in the future.'),
          )
        : undefined,
    );
    renderPanel();
    const fresh = await screen.findByRole('listitem', { name: 'HDFC Savings' });
    fireEvent.click(within(fresh).getByRole('button', { name: 'Record snapshot' }));
    const form = within(fresh).getByRole('form', { name: 'Record snapshot · HDFC Savings' });

    fireEvent.change(within(form).getByLabelText('Boundary'), { target: { value: 'AS_OF_TIMESTAMP' } });
    fireEvent.change(within(form).getByLabelText('Balance (₹ INR)'), { target: { value: '100' } });
    fireEvent.change(within(form).getByLabelText('Date and time'), {
      target: { value: '2999-01-01T10:00' },
    });
    fireEvent.click(within(form).getByRole('button', { name: 'Save snapshot' }));

    const alert = await within(form).findByRole('alert');
    expect(alert).toHaveTextContent('That balance is dated in the future');
    expect(alert).toHaveTextContent('SNAPSHOT_BOUNDARY_IN_FUTURE');
    expect(within(form).getByLabelText('Balance (₹ INR)')).toHaveValue('100');
  });

  it('validates the snapshot amount before sending anything', async () => {
    const fetchMock = routes(() => undefined);
    renderPanel();
    const fresh = await screen.findByRole('listitem', { name: 'HDFC Savings' });
    fireEvent.click(within(fresh).getByRole('button', { name: 'Record snapshot' }));
    const form = within(fresh).getByRole('form', { name: 'Record snapshot · HDFC Savings' });
    fireEvent.change(within(form).getByLabelText('Balance (₹ INR)'), { target: { value: '12.345' } });
    fireEvent.click(within(form).getByRole('button', { name: 'Save snapshot' }));

    expect(await within(form).findByText(/at most 2 decimal places/)).toBeInTheDocument();
    expect(fetchMock.mock.calls.filter(([, i]) => i.method === 'POST')).toHaveLength(0);
  });

  it('archives an account with PATCH and can show archived accounts', async () => {
    const fetchMock = routes((url, init) => {
      if (init.method === 'PATCH') {
        return jsonResponse(200, account({ id: 'a-miss', is_archived: true }));
      }
      if (url.includes('include_archived=true')) {
        return jsonResponse(200, [account({ id: 'old', name: 'Old wallet', is_archived: true })]);
      }
      return undefined;
    });
    renderPanel();
    const cash = await screen.findByRole('listitem', { name: 'Cash' });
    fireEvent.click(within(cash).getByRole('button', { name: 'Archive' }));
    await waitFor(() => {
      expect(fetchMock.mock.calls.some(([, i]) => i.method === 'PATCH')).toBe(true);
    });
    const patch = fetchMock.mock.calls.find(([, i]) => i.method === 'PATCH');
    expect(patch?.[0]).toBe('http://localhost:8000/api/v1/accounts/a-miss');
    expect(sentJson(patch?.[1])).toEqual({ is_archived: true });

    fireEvent.click(screen.getByLabelText('Show archived'));
    const old = await screen.findByRole('listitem', { name: 'Old wallet' });
    expect(within(old).getByText('(archived)')).toBeInTheDocument();
    expect(within(old).getByRole('button', { name: 'Unarchive' })).toBeInTheDocument();
    expect(within(old).queryByRole('button', { name: 'Record snapshot' })).toBeNull();
  });

  it('replaces the panel when the account is being deleted', async () => {
    routes(() =>
      jsonResponse(403, envelope('ACCOUNT_DELETION_IN_PROGRESS', 'Account deletion is in progress.')),
    );
    renderPanel();
    expect(await screen.findByText('Account deletion in progress')).toBeInTheDocument();
    expect(screen.queryByRole('form', { name: 'Add account' })).toBeNull();
  });
});
