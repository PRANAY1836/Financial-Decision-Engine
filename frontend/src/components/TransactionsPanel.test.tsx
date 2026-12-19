import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AuthProvider } from '../auth/AuthProvider.tsx';
import type { Transaction } from '../lib/apiClient.ts';
import { fakeAuthGateway, TEST_SESSION } from '../test/fakeAuthGateway.ts';
import {
  account,
  category,
  envelope,
  jsonResponse,
  sentJson,
  transaction,
  transfer,
  type FetchFn,
} from '../test/fixtures.ts';
import { TransactionsPanel } from './TransactionsPanel.tsx';

const BASE = 'http://localhost:8000/api/v1';
const ACCOUNTS = [
  account({ id: 'acc-1', name: 'HDFC Savings' }),
  account({ id: 'acc-2', name: 'ICICI Salary' }),
  account({ id: 'acc-3', name: 'Old Wallet', is_archived: true }),
];
const CATEGORIES = [
  category({ id: 'cat-1', name: 'Groceries' }),
  category({ id: 'cat-2', name: 'Salary', kind: 'INCOME' }),
  category({ id: 'cat-3', name: 'Old', is_archived: true }),
];
const TRANSACTIONS: Transaction[] = [
  transaction({ id: 'txn-1', amount_inr: '125000.50', merchant_or_title: 'Big Basket' }),
  transaction({
    id: 'txn-2',
    txn_type: 'INCOME',
    direction: 'CREDIT',
    amount_inr: '90000.00',
    category_id: 'cat-2',
    account_id: 'acc-2',
    merchant_or_title: 'Salary December',
    status: 'PENDING',
  }),
  transaction({
    id: 'leg-out',
    txn_type: 'TRANSFER_OUT',
    category_id: null,
    transfer_id: 'trf-1',
    amount_inr: '5000.00',
    merchant_or_title: 'Transfer to ICICI Salary',
  }),
];

type Handler = (url: string, init: RequestInit) => Response | undefined;

function routes(handler: Handler = () => undefined) {
  const fetchMock = vi.fn<FetchFn>((url, init) => {
    const handled = handler(url, init);
    if (handled) {
      return Promise.resolve(handled);
    }
    if (url.startsWith(`${BASE}/accounts`)) {
      return Promise.resolve(jsonResponse(200, ACCOUNTS));
    }
    if (url.startsWith(`${BASE}/categories`)) {
      return Promise.resolve(jsonResponse(200, CATEGORIES));
    }
    return Promise.resolve(jsonResponse(200, TRANSACTIONS));
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

function transactionGets(fetchMock: ReturnType<typeof routes>) {
  return fetchMock.mock.calls
    .filter(([url, init]) => init.method === 'GET' && url.startsWith(`${BASE}/transactions`))
    .map(([url]) => url);
}

function renderPanel() {
  render(
    <AuthProvider gateway={fakeAuthGateway(TEST_SESSION).gateway}>
      <TransactionsPanel accessToken={TEST_SESSION.accessToken} />
    </AuthProvider>,
  );
}

describe('TransactionsPanel', () => {
  beforeEach(() => {
    vi.stubEnv('VITE_API_BASE_URL', 'http://localhost:8000');
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('lists transactions with INR amounts, names and badges', async () => {
    routes();
    renderPanel();

    const list = await screen.findByRole('list', { name: 'Transactions' });
    const expense = within(list).getByRole('listitem', { name: 'Big Basket, 2026-12-10' });
    expect(expense).toHaveTextContent('− ₹1,25,000.50');
    expect(expense).toHaveTextContent('HDFC Savings');
    await waitFor(() => {
      expect(expense).toHaveTextContent('Groceries');
    });
    expect(within(expense).getByText('Expense')).toBeInTheDocument();
    expect(within(expense).getByText('Posted')).toBeInTheDocument();

    const income = within(list).getByRole('listitem', { name: 'Salary December, 2026-12-10' });
    expect(income).toHaveTextContent('+ ₹90,000.00');
    expect(income).toHaveTextContent('ICICI Salary');
    expect(within(income).getByText('Pending')).toBeInTheDocument();

    const leg = within(list).getByRole('listitem', { name: 'Transfer to ICICI Salary, 2026-12-10' });
    expect(within(leg).getByText('Transfer out')).toBeInTheDocument();
    expect(
      within(leg).getByRole('button', { name: 'Void transfer Transfer to ICICI Salary' }),
    ).toBeInTheDocument();
  });

  it('filters by account, type and voided state', async () => {
    const fetchMock = routes();
    renderPanel();
    await screen.findByRole('list', { name: 'Transactions' });
    const accountFilter = screen.getByLabelText('Filter by account');
    await within(accountFilter).findByRole('option', { name: 'ICICI Salary' });

    fireEvent.change(accountFilter, { target: { value: 'acc-2' } });
    fireEvent.change(screen.getByLabelText('Filter by type'), { target: { value: 'INCOME' } });
    fireEvent.click(screen.getByLabelText('Show voided'));

    await waitFor(() => {
      expect(transactionGets(fetchMock)).toContain(
        `${BASE}/transactions?account_id=acc-2&txn_type=INCOME&include_voided=true&limit=100`,
      );
    });
    expect(transactionGets(fetchMock)[0]).toBe(`${BASE}/transactions?limit=100`);
    // Archived accounts stay filterable so their history is reachable.
    expect(screen.getByRole('option', { name: 'Old Wallet (archived)' })).toBeInTheDocument();
  });

  it('shows voided entries struck through with their reason and no void button', async () => {
    routes((url) =>
      url.startsWith(`${BASE}/transactions`)
        ? jsonResponse(200, [
            transaction({
              status: 'VOIDED',
              voided_at: '2026-12-12T00:00:00Z',
              void_reason: 'duplicate',
            }),
          ])
        : undefined,
    );
    renderPanel();
    const row = await screen.findByRole('listitem', { name: 'Big Basket, 2026-12-10' });
    expect(within(row).getByText('Voided')).toBeInTheDocument();
    expect(row).toHaveTextContent('Void reason: duplicate');
    expect(within(row).queryByRole('button')).toBeNull();
  });

  it('adds an expense with only active accounts and matching categories', async () => {
    const fetchMock = routes((_url, init) =>
      init.method === 'POST' ? jsonResponse(201, transaction({ id: 'new' })) : undefined,
    );
    renderPanel();
    const form = await screen.findByRole('form', { name: 'Add transaction' });
    await within(form).findByRole('option', { name: 'HDFC Savings' });

    expect(within(form).queryByRole('option', { name: 'Old Wallet' })).toBeNull();
    expect(within(form).queryByRole('option', { name: 'Salary' })).toBeNull();
    expect(within(form).queryByRole('option', { name: 'Old' })).toBeNull();

    fireEvent.change(within(form).getByLabelText('Account'), { target: { value: 'acc-1' } });
    fireEvent.change(within(form).getByLabelText('Amount (₹)'), { target: { value: '1,250.5' } });
    fireEvent.change(within(form).getByLabelText('Date'), { target: { value: '2026-12-13' } });
    fireEvent.change(within(form).getByLabelText('Merchant or title'), {
      target: { value: ' Big Basket ' },
    });
    fireEvent.change(within(form).getByLabelText('Category'), { target: { value: 'cat-1' } });
    fireEvent.click(within(form).getByRole('button', { name: 'Add expense' }));

    await waitFor(() => {
      expect(transactionGets(fetchMock)).toHaveLength(2);
    });
    const post = fetchMock.mock.calls.find(([, init]) => init.method === 'POST');
    expect(post?.[0]).toBe(`${BASE}/transactions`);
    expect(sentJson(post?.[1])).toEqual({
      account_id: 'acc-1',
      txn_type: 'EXPENSE',
      amount_inr: '1250.50',
      txn_date: '2026-12-13',
      merchant_or_title: 'Big Basket',
      category_id: 'cat-1',
      status: 'POSTED',
    });
    expect(within(form).getByLabelText('Amount (₹)')).toHaveValue('');
  });

  it('switching to income offers income categories and clears an expense category', async () => {
    routes();
    renderPanel();
    const form = await screen.findByRole('form', { name: 'Add transaction' });
    await within(form).findByRole('option', { name: 'Groceries' });
    fireEvent.change(within(form).getByLabelText('Category'), { target: { value: 'cat-1' } });
    fireEvent.change(within(form).getByLabelText('Type'), { target: { value: 'INCOME' } });

    expect(within(form).getByLabelText('Category')).toHaveValue('');
    expect(within(form).getByRole('option', { name: 'Salary' })).toBeInTheDocument();
    expect(within(form).queryByRole('option', { name: 'Groceries' })).toBeNull();
    expect(within(form).getByRole('button', { name: 'Add income' })).toBeInTheDocument();
  });

  it('validates locally before calling the API', async () => {
    const fetchMock = routes();
    renderPanel();
    const form = await screen.findByRole('form', { name: 'Add transaction' });
    fireEvent.change(within(form).getByLabelText('Amount (₹)'), { target: { value: '0' } });
    fireEvent.click(within(form).getByRole('button', { name: 'Add expense' }));

    expect(await within(form).findByText(/Enter an amount above zero/)).toBeInTheDocument();
    expect(within(form).getByText('Choose an account.')).toBeInTheDocument();
    expect(within(form).getByText(/Enter a title/)).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([, init]) => init.method === 'POST')).toBe(false);
  });

  it('shows API errors such as a category kind mismatch inline', async () => {
    routes((_url, init) =>
      init.method === 'POST'
        ? jsonResponse(422, envelope('CATEGORY_KIND_MISMATCH', 'mismatch'))
        : undefined,
    );
    renderPanel();
    const form = await screen.findByRole('form', { name: 'Add transaction' });
    await within(form).findByRole('option', { name: 'HDFC Savings' });
    fireEvent.change(within(form).getByLabelText('Account'), { target: { value: 'acc-1' } });
    fireEvent.change(within(form).getByLabelText('Amount (₹)'), { target: { value: '5' } });
    fireEvent.change(within(form).getByLabelText('Merchant or title'), { target: { value: 'x' } });
    fireEvent.click(within(form).getByRole('button', { name: 'Add expense' }));

    const alert = await within(form).findByRole('alert');
    expect(alert).toHaveTextContent('expenses and refunds use expense categories');
    expect(alert).toHaveTextContent('CATEGORY_KIND_MISMATCH');
  });

  it('records a transfer between two different accounts', async () => {
    const fetchMock = routes((url, init) =>
      init.method === 'POST' && url === `${BASE}/transfers`
        ? jsonResponse(201, transfer())
        : undefined,
    );
    renderPanel();
    await screen.findByRole('form', { name: 'Add transaction' });
    fireEvent.click(screen.getByRole('button', { name: 'Transfer' }));
    const form = await screen.findByRole('form', { name: 'Transfer between accounts' });

    fireEvent.change(within(form).getByLabelText('From account'), { target: { value: 'acc-1' } });
    fireEvent.change(within(form).getByLabelText('To account'), { target: { value: 'acc-1' } });
    fireEvent.change(within(form).getByLabelText('Transfer amount (₹)'), {
      target: { value: '5000' },
    });
    fireEvent.click(within(form).getByRole('button', { name: 'Record transfer' }));
    expect(await within(form).findByText('Choose two different accounts.')).toBeInTheDocument();

    fireEvent.change(within(form).getByLabelText('To account'), { target: { value: 'acc-2' } });
    fireEvent.click(within(form).getByRole('button', { name: 'Record transfer' }));
    await waitFor(() => {
      expect(fetchMock.mock.calls.some(([, init]) => init.method === 'POST')).toBe(true);
    });
    const post = fetchMock.mock.calls.find(([, init]) => init.method === 'POST');
    expect(sentJson(post?.[1])).toMatchObject({
      from_account_id: 'acc-1',
      to_account_id: 'acc-2',
      amount_inr: '5000.00',
    });
  });

  it('voids a transaction only after confirmation, with an optional reason', async () => {
    const fetchMock = routes((url, init) =>
      init.method === 'POST' && url.endsWith('/void')
        ? jsonResponse(200, transaction({ status: 'VOIDED', voided_at: '2026-12-12T00:00:00Z' }))
        : undefined,
    );
    renderPanel();
    fireEvent.click(await screen.findByRole('button', { name: 'Void Big Basket' }));

    const dialog = screen.getByRole('alertdialog', { name: 'Void transaction?' });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByRole('alertdialog')).toBeNull();
    expect(fetchMock.mock.calls.some(([, init]) => init.method === 'POST')).toBe(false);

    fireEvent.click(screen.getByRole('button', { name: 'Void Big Basket' }));
    const again = screen.getByRole('alertdialog', { name: 'Void transaction?' });
    fireEvent.change(within(again).getByLabelText('Reason (optional)'), {
      target: { value: ' duplicate ' },
    });
    fireEvent.click(within(again).getByRole('button', { name: 'Confirm void' }));

    await waitFor(() => {
      expect(screen.queryByRole('alertdialog')).toBeNull();
    });
    const post = fetchMock.mock.calls.find(([, init]) => init.method === 'POST');
    expect(post?.[0]).toBe(`${BASE}/transactions/txn-1/void`);
    expect(sentJson(post?.[1])).toEqual({ void_reason: 'duplicate' });
    await waitFor(() => {
      expect(transactionGets(fetchMock)).toHaveLength(2);
    });
  });

  it('voids a transfer leg through its transfer', async () => {
    const fetchMock = routes((url, init) =>
      init.method === 'POST' && url.endsWith('/void')
        ? jsonResponse(200, transfer({ status: 'VOIDED', voided_at: '2026-12-12T00:00:00Z' }))
        : undefined,
    );
    renderPanel();
    fireEvent.click(
      await screen.findByRole('button', { name: 'Void transfer Transfer to ICICI Salary' }),
    );
    const dialog = screen.getByRole('alertdialog', { name: 'Void transfer?' });
    expect(dialog).toHaveTextContent('both of its legs');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm void' }));

    await waitFor(() => {
      expect(fetchMock.mock.calls.some(([, init]) => init.method === 'POST')).toBe(true);
    });
    const post = fetchMock.mock.calls.find(([, init]) => init.method === 'POST');
    expect(post?.[0]).toBe(`${BASE}/transfers/trf-1/void`);
    expect(post?.[1].body).toBeUndefined();
  });

  it('reports a failed void cleanly', async () => {
    routes((url, init) =>
      init.method === 'POST' && url.endsWith('/void')
        ? jsonResponse(409, envelope('TRANSACTION_ALREADY_VOIDED', 'already'))
        : undefined,
    );
    renderPanel();
    fireEvent.click(await screen.findByRole('button', { name: 'Void Big Basket' }));
    fireEvent.click(screen.getByRole('button', { name: 'Confirm void' }));

    const alert = await screen.findByText(/This transaction is already voided/);
    expect(alert).toHaveTextContent('TRANSACTION_ALREADY_VOIDED');
    expect(screen.queryByRole('alertdialog')).toBeNull();
  });

  it('replaces the panel with the lockout notice on 403', async () => {
    routes((url) =>
      url.startsWith(`${BASE}/transactions`)
        ? jsonResponse(403, envelope('ACCOUNT_DELETION_IN_PROGRESS', 'locked'))
        : undefined,
    );
    renderPanel();
    expect(await screen.findByText('Account deletion in progress')).toBeInTheDocument();
    expect(screen.queryByRole('form')).toBeNull();
  });

  it('asks for an account before any entry can be recorded', async () => {
    routes((url) => (url.startsWith(`${BASE}/accounts`) ? jsonResponse(200, []) : undefined));
    renderPanel();
    expect(await screen.findByText(/Add an account under/)).toBeInTheDocument();
    expect(screen.queryByRole('form')).toBeNull();
  });
});
