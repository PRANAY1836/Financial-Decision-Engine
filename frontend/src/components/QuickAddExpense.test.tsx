import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { account, category, jsonResponse, sentJson, transaction, type FetchFn } from '../test/fixtures.ts';
import { QuickAddExpense } from './QuickAddExpense.tsx';

const BASE = 'http://localhost:8000/api/v1';

function serve(accounts = [account()]) {
  const fetchMock = vi.fn<FetchFn>((url, init) => {
    if (init.method === 'POST' && url === `${BASE}/transactions`) {
      return Promise.resolve(jsonResponse(201, transaction()));
    }
    if (url.startsWith(`${BASE}/categories`)) {
      return Promise.resolve(jsonResponse(200, [category({ id: 'cat-1', name: 'Groceries' })]));
    }
    return Promise.resolve(jsonResponse(200, accounts));
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

function open(overrides: Partial<Parameters<typeof QuickAddExpense>[0]> = {}) {
  const props = {
    accessToken: 'token',
    onClose: vi.fn(),
    onLogged: vi.fn(),
    onAddAccount: vi.fn(),
    ...overrides,
  };
  render(<QuickAddExpense {...props} />);
  return props;
}

describe('QuickAddExpense', () => {
  beforeEach(() => {
    vi.stubEnv('VITE_API_BASE_URL', 'http://localhost:8000');
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('shows a labelled dialog with a loading skeleton, then the shared transaction form', async () => {
    serve();
    open();
    const dialog = screen.getByRole('dialog', { name: 'Log expense' });
    expect(within(dialog).getByRole('status')).toHaveTextContent('Loading accounts…');
    expect(await within(dialog).findByLabelText('Amount (₹)')).toBeInTheDocument();
  });

  it('logs through the same POST /transactions call, then reports and closes', async () => {
    const fetchMock = serve();
    const props = open();
    const amount = await screen.findByLabelText('Amount (₹)');
    fireEvent.change(amount, { target: { value: '450' } });
    fireEvent.change(screen.getByLabelText('Merchant or title'), { target: { value: 'Bigbasket' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add expense' }));

    await waitFor(() => {
      expect(props.onLogged).toHaveBeenCalledTimes(1);
    });
    expect(props.onClose).toHaveBeenCalled();
    const post = fetchMock.mock.calls.find(([url, init]) => init.method === 'POST' && url === `${BASE}/transactions`);
    expect(sentJson(post?.[1])).toMatchObject({ amount_inr: '450.00', merchant_or_title: 'Bigbasket' });
  });

  it('guides a user with no accounts to add one', async () => {
    serve([]);
    const props = open();
    fireEvent.click(await screen.findByRole('button', { name: 'Add your first account' }));
    expect(props.onClose).toHaveBeenCalled();
    expect(props.onAddAccount).toHaveBeenCalledTimes(1);
  });

  it('closes on Escape and on the backdrop', async () => {
    serve();
    const props = open();
    await screen.findByLabelText('Amount (₹)');
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(props.onClose).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole('button', { name: 'Close log expense' }));
    expect(props.onClose).toHaveBeenCalledTimes(2);
  });
});
