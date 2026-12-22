import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AuthProvider } from '../auth/AuthProvider.tsx';
import { fakeAuthGateway, TEST_SESSION } from '../test/fakeAuthGateway.ts';
import {
  account,
  allocation,
  envelope,
  jsonResponse,
  savingsGoal,
  sentJson,
  type FetchFn,
} from '../test/fixtures.ts';
import { SavingsPanel } from './SavingsPanel.tsx';

const BASE = 'http://localhost:8000/api/v1';

type Handler = (url: string, init: RequestInit) => Response | undefined;

function routes(handler: Handler = () => undefined) {
  const fetchMock = vi.fn<FetchFn>((url, init) => {
    const handled = handler(url, init);
    if (handled) {
      return Promise.resolve(handled);
    }
    if (url.startsWith(`${BASE}/accounts`)) {
      return Promise.resolve(jsonResponse(200, [account()]));
    }
    if (url.includes('/allocations')) {
      return Promise.resolve(jsonResponse(200, [allocation()]));
    }
    return Promise.resolve(jsonResponse(200, [savingsGoal()]));
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

function calls(fetchMock: ReturnType<typeof routes>, method: string, path: string) {
  return fetchMock.mock.calls.filter(
    ([url, init]) => init.method === method && url === `${BASE}${path}`,
  );
}

function renderPanel() {
  render(
    <AuthProvider gateway={fakeAuthGateway(TEST_SESSION).gateway}>
      <SavingsPanel accessToken={TEST_SESSION.accessToken} />
    </AuthProvider>,
  );
}

describe('SavingsPanel', () => {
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

  it('lists goals with totals and a progress bar that never overflows', async () => {
    routes((url) =>
      url === `${BASE}/savings-goals`
        ? jsonResponse(200, [
            savingsGoal(),
            savingsGoal({
              id: 'goal-2',
              name: 'Laptop',
              target_amount_inr: '60000.00',
              earmarked_total_inr: '70000.00',
              planned_total_inr: '70000.00',
              completed_total_inr: '0.00',
              progress_pct: '116.67',
              dedicated_account_id: null,
              target_date: null,
            }),
          ])
        : undefined,
    );
    renderPanel();
    const fund = await screen.findByRole('listitem', {
      name: 'Emergency fund',
    });
    expect(
      within(fund).getByText(/₹25,000.00 of ₹1,00,000.00 earmarked · 25.00%/),
    ).toBeInTheDocument();
    expect(within(fund).getByText(/₹10,000.00 completed, ₹15,000.00 planned/)).toBeInTheDocument();
    expect(within(fund).getByText(/by 2027-03-31 · HDFC Savings/)).toBeInTheDocument();
    expect(within(fund).getByRole('progressbar')).toHaveAttribute('aria-valuenow', '25');
    const laptop = screen.getByRole('listitem', { name: 'Laptop' });
    expect(within(laptop).getByRole('progressbar')).toHaveAttribute('aria-valuenow', '100');
    expect(within(laptop).getByText(/116.67%/)).toBeInTheDocument();
  });

  it('creates a goal and reloads the list', async () => {
    const fetchMock = routes((_url, init) =>
      init.method === 'POST'
        ? jsonResponse(201, savingsGoal({ id: 'goal-9', name: 'Car' }))
        : undefined,
    );
    renderPanel();
    await screen.findByRole('listitem', { name: 'Emergency fund' });
    const form = screen.getByRole('form', { name: 'New savings goal' });

    fireEvent.click(within(form).getByRole('button', { name: 'Create goal' }));
    expect(await within(form).findByText('Give the goal a name.')).toBeInTheDocument();
    expect(calls(fetchMock, 'POST', '/savings-goals')).toHaveLength(0);

    fireEvent.change(within(form).getByLabelText('Goal name'), {
      target: { value: ' Car ' },
    });
    fireEvent.change(within(form).getByLabelText('Target (₹)'), {
      target: { value: '5,00,000' },
    });
    fireEvent.change(within(form).getByLabelText('Dedicated account (optional)'), {
      target: { value: 'acc-1' },
    });
    fireEvent.click(within(form).getByRole('button', { name: 'Create goal' }));

    await waitFor(() => {
      expect(calls(fetchMock, 'POST', '/savings-goals')).toHaveLength(1);
    });
    expect(sentJson(calls(fetchMock, 'POST', '/savings-goals')[0]?.[1])).toEqual({
      name: 'Car',
      target_amount_inr: '500000.00',
      dedicated_account_id: 'acc-1',
    });
    await waitFor(() => {
      expect(calls(fetchMock, 'GET', '/savings-goals')).toHaveLength(2);
    });
    expect(within(form).getByLabelText('Goal name')).toHaveValue('');
  });

  it('shows a name conflict inline', async () => {
    routes((_url, init) =>
      init.method === 'POST' ? jsonResponse(409, envelope('GOAL_NAME_CONFLICT', 'dup')) : undefined,
    );
    renderPanel();
    await screen.findByRole('listitem', { name: 'Emergency fund' });
    const form = screen.getByRole('form', { name: 'New savings goal' });
    fireEvent.change(within(form).getByLabelText('Goal name'), {
      target: { value: 'emergency FUND' },
    });
    fireEvent.change(within(form).getByLabelText('Target (₹)'), {
      target: { value: '1' },
    });
    fireEvent.click(within(form).getByRole('button', { name: 'Create goal' }));
    expect(
      await screen.findByText(/already have an active savings goal with this name/),
    ).toBeInTheDocument();
  });

  it('edits, archives and shows archived goals', async () => {
    const fetchMock = routes((_url, init) =>
      init.method === 'PATCH' ? jsonResponse(200, savingsGoal()) : undefined,
    );
    renderPanel();
    const fund = await screen.findByRole('listitem', {
      name: 'Emergency fund',
    });

    fireEvent.click(within(fund).getByRole('button', { name: 'Edit Emergency fund' }));
    const edit = within(fund).getByRole('form', {
      name: 'Edit Emergency fund',
    });
    expect(within(edit).getByLabelText('Target (₹)')).toHaveValue('100000.00');
    fireEvent.change(within(edit).getByLabelText('Target (₹)'), {
      target: { value: '120000' },
    });
    fireEvent.change(within(edit).getByLabelText('Target date (optional)'), {
      target: { value: '' },
    });
    fireEvent.click(within(edit).getByRole('button', { name: 'Save goal' }));
    await waitFor(() => {
      expect(calls(fetchMock, 'PATCH', '/savings-goals/goal-1')).toHaveLength(1);
    });
    expect(sentJson(calls(fetchMock, 'PATCH', '/savings-goals/goal-1')[0]?.[1])).toEqual({
      name: 'Emergency fund',
      target_amount_inr: '120000.00',
      target_date: null,
      dedicated_account_id: 'acc-1',
      note: null,
    });

    fireEvent.click(within(fund).getByRole('button', { name: 'Archive Emergency fund' }));
    await waitFor(() => {
      expect(calls(fetchMock, 'PATCH', '/savings-goals/goal-1')).toHaveLength(2);
    });
    expect(sentJson(calls(fetchMock, 'PATCH', '/savings-goals/goal-1')[1]?.[1])).toEqual({
      is_archived: true,
    });

    fireEvent.click(screen.getByLabelText('Show archived goals'));
    await waitFor(() => {
      expect(calls(fetchMock, 'GET', '/savings-goals?include_archived=true')).toHaveLength(1);
    });
  });

  it('adds allocations and toggles their status, reloading the goal totals', async () => {
    const fetchMock = routes((_url, init) => {
      if (init.method === 'POST') {
        return jsonResponse(201, allocation({ id: 'alloc-2' }));
      }
      if (init.method === 'PATCH') {
        return jsonResponse(200, allocation({ status: 'COMPLETED' }));
      }
      return undefined;
    });
    renderPanel();
    const fund = await screen.findByRole('listitem', {
      name: 'Emergency fund',
    });
    fireEvent.click(
      within(fund).getByRole('button', {
        name: 'Allocations for Emergency fund',
      }),
    );

    const item = await within(fund).findByRole('listitem', {
      name: '₹10,000.00 on 2026-12-20',
    });
    expect(within(item).getByText('Planned', { selector: 'span' })).toBeInTheDocument();
    expect(within(item).getByText(/Earmark from HDFC Savings/)).toBeInTheDocument();

    fireEvent.change(within(item).getByLabelText('Status of ₹10,000.00 on 2026-12-20'), {
      target: { value: 'COMPLETED' },
    });
    await waitFor(() => {
      expect(calls(fetchMock, 'PATCH', '/savings-allocations/alloc-1')).toHaveLength(1);
    });
    expect(sentJson(calls(fetchMock, 'PATCH', '/savings-allocations/alloc-1')[0]?.[1])).toEqual({
      status: 'COMPLETED',
    });
    await waitFor(() => {
      expect(calls(fetchMock, 'GET', '/savings-goals')).toHaveLength(2);
    });

    const form = within(fund).getByRole('form', {
      name: 'Add an allocation to Emergency fund',
    });
    expect(within(form).getByLabelText('Allocation date')).toHaveValue('2026-12-15');
    fireEvent.change(within(form).getByLabelText('Amount (₹)'), {
      target: { value: '0' },
    });
    fireEvent.click(within(form).getByRole('button', { name: 'Add allocation' }));
    expect(await within(form).findByText(/Enter an amount above zero/)).toBeInTheDocument();

    fireEvent.change(within(form).getByLabelText('Amount (₹)'), {
      target: { value: '2500' },
    });
    fireEvent.click(within(form).getByRole('button', { name: 'Add allocation' }));
    await waitFor(() => {
      expect(calls(fetchMock, 'POST', '/savings-goals/goal-1/allocations')).toHaveLength(1);
    });
    expect(sentJson(calls(fetchMock, 'POST', '/savings-goals/goal-1/allocations')[0]?.[1])).toEqual(
      {
        allocation_date: '2026-12-15',
        amount_inr: '2500.00',
      },
    );
  });

  it('freezes the allocations of an archived goal', async () => {
    routes((url) =>
      url.endsWith('include_archived=true') || url === `${BASE}/savings-goals`
        ? jsonResponse(200, [savingsGoal({ is_archived: true })])
        : undefined,
    );
    renderPanel();
    const fund = await screen.findByRole('listitem', {
      name: 'Emergency fund',
    });
    expect(within(fund).getByText('Archived')).toBeInTheDocument();
    expect(
      within(fund).getByRole('button', { name: 'Unarchive Emergency fund' }),
    ).toBeInTheDocument();
    fireEvent.click(
      within(fund).getByRole('button', {
        name: 'Allocations for Emergency fund',
      }),
    );
    const select = await within(fund).findByLabelText('Status of ₹10,000.00 on 2026-12-20');
    expect(select).toBeDisabled();
    expect(
      within(fund).getByText(/Unarchive this goal to change its allocations/),
    ).toBeInTheDocument();
    expect(within(fund).queryByRole('form', { name: /Add an allocation/ })).toBeNull();
  });

  it('replaces the panel when the account is being deleted', async () => {
    routes((url) =>
      url.startsWith(`${BASE}/savings-goals`)
        ? jsonResponse(403, envelope('ACCOUNT_DELETION_IN_PROGRESS', 'locked'))
        : undefined,
    );
    renderPanel();
    expect(await screen.findByText('Account deletion in progress')).toBeInTheDocument();
  });

  it('draws a progress ring with % funded and the amount still to go', async () => {
    routes((url) =>
      url === `${BASE}/savings-goals`
        ? jsonResponse(200, [
            savingsGoal(),
            savingsGoal({
              id: 'goal-2',
              name: 'Laptop',
              target_amount_inr: '60000.00',
              earmarked_total_inr: '60000.00',
              progress_pct: '100.00',
            }),
          ])
        : undefined,
    );
    renderPanel();

    const emergency = await screen.findByRole('listitem', { name: 'Emergency fund' });
    expect(within(emergency).getByRole('img', { name: 'Emergency fund 25 percent funded' })).toHaveTextContent('25%');
    expect(within(emergency).getByText('₹75,000.00 to go')).toBeInTheDocument();
    const laptop = screen.getByRole('listitem', { name: 'Laptop' });
    expect(within(laptop).getByText('Target reached')).toBeInTheDocument();
  });
});
