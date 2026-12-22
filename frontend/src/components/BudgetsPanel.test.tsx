import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AuthProvider } from '../auth/AuthProvider.tsx';
import type { Budget } from '../lib/apiClient.ts';
import { fakeAuthGateway, TEST_SESSION } from '../test/fakeAuthGateway.ts';
import {
  budget,
  category,
  envelope,
  jsonResponse,
  sentJson,
  type FetchFn,
} from '../test/fixtures.ts';
import { BudgetsPanel } from './BudgetsPanel.tsx';

const BASE = 'http://localhost:8000/api/v1';
const CATEGORIES = [
  category({ id: 'cat-1', name: 'Groceries' }),
  category({ id: 'cat-4', name: 'Dining' }),
  category({ id: 'cat-3', name: 'Old', is_archived: true }),
];

type Handler = (url: string, init: RequestInit) => Response | undefined;

function routes(budgets: Budget[], handler: Handler = () => undefined) {
  const fetchMock = vi.fn<FetchFn>((url, init) => {
    const handled = handler(url, init);
    if (handled) {
      return Promise.resolve(handled);
    }
    if (url.startsWith(`${BASE}/categories`)) {
      return Promise.resolve(jsonResponse(200, CATEGORIES));
    }
    return Promise.resolve(jsonResponse(200, budgets));
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

function renderPanel() {
  render(
    <AuthProvider gateway={fakeAuthGateway(TEST_SESSION).gateway}>
      <BudgetsPanel accessToken={TEST_SESSION.accessToken} />
    </AuthProvider>,
  );
}

describe('BudgetsPanel', () => {
  beforeEach(() => {
    vi.stubEnv('VITE_API_BASE_URL', 'http://localhost:8000');
    vi.stubEnv('TZ', 'UTC');
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-12-15T06:00:00Z'));
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it('loads the current month and shows spent, remaining and pace', async () => {
    const fetchMock = routes([
      budget(),
      budget({
        id: 'bud-2',
        category_id: 'cat-4',
        category_name: 'Dining',
        limit_inr: '600.00',
        spent_inr: '700.05',
        remaining_inr: '-100.05',
        utilization_pct: '116.68',
        is_over_budget: true,
      }),
    ]);
    renderPanel();

    const groceries = await screen.findByRole('listitem', { name: 'Groceries' });
    expect(within(groceries).getByText(/Spent ₹3,000.50 of ₹12,000.00/)).toBeInTheDocument();
    expect(within(groceries).getByText(/₹8,999.50 left/)).toBeInTheDocument();
    expect(within(groceries).getByText('On track')).toBeInTheDocument();
    expect(within(groceries).getByRole('progressbar')).toHaveAttribute('aria-valuenow', '25');

    const dining = screen.getByRole('listitem', { name: 'Dining' });
    expect(within(dining).getByText(/₹100.05 over/)).toBeInTheDocument();
    expect(within(dining).getByText('Over budget')).toBeInTheDocument();
    expect(within(dining).getByRole('progressbar')).toHaveAttribute('aria-valuenow', '100');

    expect(screen.getByText('48% of the month has passed.')).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith(`${BASE}/budgets?month=2026-12`, expect.anything());
    expect(fetchMock).toHaveBeenCalledWith(`${BASE}/categories?kind=EXPENSE`, expect.anything());
    // Both active expense categories already have a limit; archived ones never count.
    expect(
      screen.getByText('Every active expense category already has a limit for 2026-12.'),
    ).toBeInTheDocument();
    expect(screen.queryByLabelText('Expense category')).toBeNull();
  });

  it('offers only active expense categories without a limit', async () => {
    routes([budget()]);
    renderPanel();
    await screen.findByRole('listitem', { name: 'Groceries' });
    const select = await screen.findByLabelText('Expense category');
    expect(within(select).getByRole('option', { name: 'Dining' })).toBeInTheDocument();
    expect(within(select).queryByRole('option', { name: 'Groceries' })).toBeNull();
    expect(within(select).queryByRole('option', { name: 'Old' })).toBeNull();
  });

  it('switches months', async () => {
    const fetchMock = routes([]);
    renderPanel();
    expect(await screen.findByText('No limits set for 2026-12 yet.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Next month' }));
    expect(await screen.findByText('No limits set for 2027-01 yet.')).toBeInTheDocument();
    expect(screen.getByText('This month has not started.')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Month'), { target: { value: '2026-06' } });
    expect(await screen.findByText('No limits set for 2026-06 yet.')).toBeInTheDocument();
    expect(screen.getByText('This month is over.')).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith(`${BASE}/budgets?month=2026-06`, expect.anything());
  });

  it('sets a new limit with a string amount and validates input', async () => {
    const fetchMock = routes([], (_url, init) =>
      init.method === 'PUT' ? jsonResponse(200, budget({ category_id: 'cat-4' })) : undefined,
    );
    renderPanel();
    await screen.findByText('No limits set for 2026-12 yet.');

    fireEvent.click(screen.getByRole('button', { name: 'Save budget' }));
    expect(await screen.findByText('Choose an expense category.')).toBeInTheDocument();
    expect(screen.getByText(/Enter a monthly limit above zero/)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Expense category'), { target: { value: 'cat-4' } });
    fireEvent.change(screen.getByLabelText('Monthly limit (₹)'), { target: { value: '8,000.5' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save budget' }));

    await waitFor(() => {
      const put = fetchMock.mock.calls.find(([, init]) => init.method === 'PUT');
      expect(put?.[0]).toBe(`${BASE}/budgets/cat-4/2026-12`);
      expect(sentJson(put?.[1])).toEqual({ limit_inr: '8000.50' });
    });
  });

  it('edits and deletes a limit after confirmation', async () => {
    const fetchMock = routes([budget()], (_url, init) => {
      if (init.method === 'PUT') {
        return jsonResponse(200, budget({ limit_inr: '15000.00' }));
      }
      if (init.method === 'DELETE') {
        return new Response(null, { status: 204 });
      }
      return undefined;
    });
    renderPanel();
    await screen.findByRole('listitem', { name: 'Groceries' });

    fireEvent.click(screen.getByRole('button', { name: 'Edit limit for Groceries' }));
    const form = screen.getByRole('form', { name: 'Edit limit for Groceries' });
    fireEvent.change(within(form).getByLabelText('Monthly limit (₹)'), {
      target: { value: '15000' },
    });
    fireEvent.click(within(form).getByRole('button', { name: 'Save limit' }));
    await waitFor(() => {
      const put = fetchMock.mock.calls.find(([, init]) => init.method === 'PUT');
      expect(put?.[0]).toBe(`${BASE}/budgets/cat-1/2026-12`);
      expect(sentJson(put?.[1])).toEqual({ limit_inr: '15000.00' });
    });

    fireEvent.click(screen.getByRole('button', { name: 'Delete budget for Groceries' }));
    const dialog = screen.getByRole('alertdialog');
    expect(dialog).toHaveTextContent('Delete the Groceries limit for 2026-12?');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm delete' }));
    await waitFor(() => {
      expect(
        fetchMock.mock.calls.some(
          ([url, init]) => init.method === 'DELETE' && url === `${BASE}/budgets/bud-1`,
        ),
      ).toBe(true);
    });
  });

  it('shows the friendly error for a non-expense category', async () => {
    routes([], (_url, init) =>
      init.method === 'PUT'
        ? jsonResponse(422, envelope('BUDGET_CATEGORY_MUST_BE_EXPENSE', 'raw'))
        : undefined,
    );
    renderPanel();
    await screen.findByText('No limits set for 2026-12 yet.');
    fireEvent.change(screen.getByLabelText('Expense category'), { target: { value: 'cat-4' } });
    fireEvent.change(screen.getByLabelText('Monthly limit (₹)'), { target: { value: '10' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save budget' }));
    expect(
      await screen.findByText('Budgets can only be set for expense categories.'),
    ).toBeInTheDocument();
  });

  it('replaces the panel when the account is being deleted', async () => {
    routes([], () => jsonResponse(403, envelope('ACCOUNT_DELETION_IN_PROGRESS', 'locked')));
    renderPanel();
    await waitFor(() => {
      expect(screen.queryByRole('heading', { name: 'Budgets' })).toBeNull();
    });
  });

  it('colours each limit by utilisation: emerald under 75 %, amber 75-99 %, rose from 100 %', async () => {
    routes([
      budget({ id: 'b1', category_id: 'cat-1', category_name: 'Groceries', limit_inr: '1000.00', spent_inr: '740.00', utilization_pct: '74.00' }),
      budget({ id: 'b2', category_id: 'cat-2', category_name: 'Dining', limit_inr: '1000.00', spent_inr: '750.00', utilization_pct: '75.00' }),
      budget({ id: 'b3', category_id: 'cat-5', category_name: 'Travel', limit_inr: '1000.00', spent_inr: '1000.00', utilization_pct: '100.00' }),
    ]);
    renderPanel();

    const fill = async (name: string) =>
      (await within(await screen.findByRole('listitem', { name })).findByRole('progressbar'))
        .firstElementChild;
    expect(await fill('Groceries')).toHaveClass('bg-emerald-500');
    expect(await fill('Dining')).toHaveClass('bg-amber-500');
    expect(await fill('Travel')).toHaveClass('bg-rose-500');
  });
});
