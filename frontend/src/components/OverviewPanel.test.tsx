import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AuthProvider } from '../auth/AuthProvider.tsx';
import type { StsResponse } from '../lib/apiClient.ts';
import { fakeAuthGateway, TEST_SESSION } from '../test/fakeAuthGateway.ts';
import { envelope, jsonResponse, stsResponse, type FetchFn } from '../test/fixtures.ts';
import { OverviewPanel } from './OverviewPanel.tsx';

const BASE = 'http://localhost:8000/api/v1';

function serve(respond: (url: string) => Response) {
  const fetchMock = vi.fn<FetchFn>((url) => Promise.resolve(respond(url)));
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

function serveSts(build: (url: string) => StsResponse = () => stsResponse()) {
  return serve((url) => jsonResponse(200, build(url)));
}

function renderPanel() {
  render(
    <AuthProvider gateway={fakeAuthGateway(TEST_SESSION).gateway}>
      <OverviewPanel accessToken={TEST_SESSION.accessToken} />
    </AuthProvider>,
  );
}

describe('OverviewPanel', () => {
  beforeEach(() => {
    vi.stubEnv('VITE_API_BASE_URL', 'http://localhost:8000');
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('shows the hero Safe-to-Spend, L vs U and the binding drivers', async () => {
    serveSts();
    renderPanel();
    expect(await screen.findByTestId('sts-amount')).toHaveTextContent('₹22,400.00');
    const hero = screen.getByRole('region', { name: 'Safe to spend today' });
    expect(within(hero).getByText(/Keeps at least ₹1,000.00/)).toBeInTheDocument();
    expect(within(hero).getByText(/Tightest day: 20 Mar 2026/)).toBeInTheDocument();
    expect(within(hero).getAllByText('₹48,400.00')).toHaveLength(2); // L and U now
    expect(within(hero).getByText('Rent')).toBeInTheDocument();
    expect(within(hero).getByText('₹20,000.00')).toBeInTheDocument();
    expect(within(hero).getByText(/Savings earmark · 16 Mar 2026/)).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument(); // no cliff
    expect(screen.queryByTestId('estimated-income-badge')).not.toBeInTheDocument();
    expect(screen.getByText('1 account(s) have no balance snapshot yet')).toBeInTheDocument();
  });

  it('renders the dual-curve chart with a table view of every day', async () => {
    serveSts();
    renderPanel();
    expect(await screen.findByTestId('sts-chart')).toBeInTheDocument();
    fireEvent.click(screen.getByText('Show the numbers as a table'));
    const table = screen.getByRole('table', { name: 'Daily liquid and unencumbered troughs' });
    const rows = within(table).getAllByRole('row');
    expect(rows).toHaveLength(16); // header + 8 horizon + 7 lookahead
    expect(within(rows[6] as HTMLElement).getByText('₹28,400.00')).toBeInTheDocument();
    expect(within(rows[6] as HTMLElement).getByText('₹23,400.00')).toBeInTheDocument();
    expect(within(rows[9] as HTMLElement).getByText('Lookahead')).toBeInTheDocument();
  });

  it('switches the horizon and the income certainty, keeping the other setting', async () => {
    const fetchMock = serveSts((url) => {
      const query = new URL(url).searchParams;
      return stsResponse({
        horizon_days: Number(query.get('horizon_days') ?? '7'),
        income_certainty:
          query.get('income_certainty') === 'INCLUDE_ESTIMATED'
            ? 'INCLUDE_ESTIMATED'
            : 'CONFIRMED_ONLY',
        includes_estimated_income: query.get('income_certainty') === 'INCLUDE_ESTIMATED',
      });
    });
    renderPanel();
    const horizon = await screen.findByRole('group', { name: 'Horizon' });
    expect(within(horizon).getByRole('button', { name: '7d' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );

    fireEvent.click(within(horizon).getByRole('button', { name: '90d' }));
    await waitFor(() => {
      expect(within(horizon).getByRole('button', { name: '90d' })).toHaveAttribute(
        'aria-pressed',
        'true',
      );
    });
    expect(fetchMock).toHaveBeenLastCalledWith(
      `${BASE}/sts?horizon_days=90&income_certainty=CONFIRMED_ONLY`,
      expect.objectContaining({ method: 'GET' }),
    );

    const certainty = screen.getByRole('group', { name: 'Income certainty' });
    fireEvent.click(within(certainty).getByRole('button', { name: 'Include estimated' }));
    expect(await screen.findByTestId('estimated-income-badge')).toHaveTextContent(
      /Includes estimated income/,
    );
    expect(fetchMock).toHaveBeenLastCalledWith(
      `${BASE}/sts?horizon_days=90&income_certainty=INCLUDE_ESTIMATED`,
      expect.objectContaining({ method: 'GET' }),
    );
    expect(within(certainty).getByRole('button', { name: 'Include estimated' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
  });

  it('shows the horizon cliff banner with the cliff date and the cliff-safe amount', async () => {
    serveSts(() =>
      stsResponse({
        horizon_cliff: {
          triggered: true,
          lookahead_days: 7,
          lookahead_start_date: '2026-03-23',
          lookahead_end_date: '2026-03-29',
          lookahead_min_unencumbered_inr: '3400.00',
          cliff_date: '2026-03-25',
          projected_unencumbered_after_sts_inr: '-19000.00',
          cliff_safe_sts_inr: '2400.00',
        },
      }),
    );
    renderPanel();
    const banner = await screen.findByRole('alert');
    expect(banner).toHaveTextContent('Horizon cliff on 25 Mar 2026');
    expect(banner).toHaveTextContent('₹3,400.00');
    expect(banner).toHaveTextContent('-₹19,000.00');
    expect(within(banner).getByTestId('cliff-safe-sts')).toHaveTextContent('₹2,400.00');
  });

  it('flags an account shortfall in the per-account health table', async () => {
    const base = stsResponse();
    const [hdfc, cash] = base.account_summaries;
    serveSts(() =>
      stsResponse({
        account_summaries: [
          ...(hdfc ? [hdfc] : []),
          ...(cash
            ? [
                {
                  ...cash,
                  min_projected_liquid_balance_inr: '-400.00',
                  min_balance_date: '2026-03-20',
                  has_account_shortfall: true,
                },
              ]
            : []),
        ],
      }),
    );
    renderPanel();
    const table = await screen.findByRole('table', { name: 'Per-account health' });
    const rows = within(table).getAllByRole('row');
    expect(rows).toHaveLength(3);
    const cashRow = rows[2] as HTMLElement;
    expect(within(cashRow).getByText('Cash')).toBeInTheDocument();
    expect(within(cashRow).getByText(/Account shortfall/)).toBeInTheDocument();
    expect(within(cashRow).getByText('-₹400.00')).toBeInTheDocument();
    expect(within(cashRow).getByText('No snapshot')).toBeInTheDocument();
    expect(within(rows[1] as HTMLElement).queryByText(/Account shortfall/)).toBeNull();
    expect(within(rows[1] as HTMLElement).getByText('Fresh')).toBeInTheDocument();
  });

  it('invites the user to add an account when there is none', async () => {
    serveSts(() => stsResponse({ account_summaries: [], binding_drivers: [] }));
    renderPanel();
    expect(await screen.findByText(/Add an account and record its balance/)).toBeInTheDocument();
  });

  it('replaces the panel when the account is being deleted', async () => {
    serve(() => jsonResponse(403, envelope('ACCOUNT_DELETION_IN_PROGRESS', 'Locked')));
    renderPanel();
    expect(await screen.findByText('Account deletion in progress')).toBeInTheDocument();
  });

  it('shows other errors inline', async () => {
    serve(() => jsonResponse(500, envelope('INTERNAL_ERROR', 'Something broke')));
    renderPanel();
    expect(await screen.findByRole('alert')).toHaveTextContent('INTERNAL_ERROR');
  });
});
