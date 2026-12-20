import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AuthProvider } from '../auth/AuthProvider.tsx';
import type { AlertCategory, AlertSeverity, AlertsResponse } from '../lib/apiClient.ts';
import { fakeAuthGateway, TEST_SESSION } from '../test/fakeAuthGateway.ts';
import {
  alertsResponse,
  alertsSummary,
  envelope,
  jsonResponse,
  type FetchFn,
} from '../test/fixtures.ts';
import { AlertsPanel } from './AlertsPanel.tsx';

const BASE = 'http://localhost:8000/api/v1';

function serve(respond: (url: string) => Response) {
  const fetchMock = vi.fn<FetchFn>((url) => Promise.resolve(respond(url)));
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

/** Behaves like the server: echoes the scenario, filters the list, keeps the full summary. */
function serveAlerts(base: AlertsResponse = alertsResponse()) {
  return serve((url) => {
    const query = new URL(url).searchParams;
    const severity = query.get('severity') as AlertSeverity | null;
    const category = query.get('category') as AlertCategory | null;
    const estimated = query.get('income_certainty') === 'INCLUDE_ESTIMATED';
    const shown = base.alerts.filter(
      (a) => (!severity || a.severity === severity) && (!category || a.category === category),
    );
    return jsonResponse(200, {
      ...base,
      horizon_days: Number(query.get('horizon_days') ?? String(base.horizon_days)),
      income_certainty: estimated ? 'INCLUDE_ESTIMATED' : 'CONFIRMED_ONLY',
      includes_estimated_income: estimated,
      severity_filter: severity,
      category_filter: category,
      alerts: shown,
      filtered_count: shown.length,
    });
  });
}

function renderPanel() {
  render(
    <AuthProvider gateway={fakeAuthGateway(TEST_SESSION).gateway}>
      <AlertsPanel accessToken={TEST_SESSION.accessToken} />
    </AuthProvider>,
  );
}

function card(title: string): HTMLElement {
  return screen.getByRole('article', { name: title });
}

describe('AlertsPanel', () => {
  beforeEach(() => {
    vi.stubEnv('VITE_API_BASE_URL', 'http://localhost:8000');
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('shows explainable cards with severity, category, evidence and the next step', async () => {
    const fetchMock = serveAlerts();
    renderPanel();
    expect(await screen.findByRole('heading', { name: 'Cash shortfall projected' })).toBeVisible();
    expect(fetchMock).toHaveBeenCalledWith(`${BASE}/alerts`, expect.anything());

    const list = screen.getByRole('list', { name: 'Alerts' });
    expect(within(list).getAllByRole('article').map((a) => a.dataset.alertKey)).toEqual([
      'SHORTFALL:aggregate',
      'BUDGET_PACE:7b0f3c2e-2c55-4f7c-9d61-3a1e5f0b9a10',
      'OVERDUE_INCOME:5d2e8f1a-3b4c-4d5e-8f6a-7b8c9d0e1f2a',
    ]);

    const shortfall = card('Cash shortfall projected');
    expect(within(shortfall).getByText('Critical')).toBeInTheDocument();
    expect(within(shortfall).getByText('Cash shortfall')).toBeInTheDocument();
    expect(within(shortfall).getByText('· 17 Mar 2026')).toBeInTheDocument();
    expect(within(shortfall).getByText(/projected to fall to -₹4,900.00/)).toBeInTheDocument();
    const lowest = within(shortfall).getByText('Lowest liquid cash').parentElement as HTMLElement;
    expect(within(lowest).getByText('-₹4,900.00')).toBeInTheDocument();
    const driver = within(shortfall).getByText('Top outflow 1 amount').parentElement as HTMLElement;
    expect(within(driver).getByText('₹25,000.00')).toBeInTheDocument();
    expect(within(shortfall).getByText(/Open the Overview tab/)).toBeInTheDocument();

    const budget = card('Travel spending ahead of pace');
    expect(within(budget).getByText('Warning')).toBeInTheDocument();
    expect(within(budget).getByText('50.00%')).toBeInTheDocument();
    expect(within(budget).getByText('March 2026')).toBeInTheDocument();
    expect(within(budget).getByText('₹2,066.67')).toBeInTheDocument();
    expect(within(budget).queryByText('7b0f3c2e-2c55-4f7c-9d61-3a1e5f0b9a10')).not.toBeVisible();
    expect(within(budget).getByText('Reference ids')).toBeInTheDocument();

    const income = card('Income not received: Freelance');
    expect(within(income).getByText('Info')).toBeInTheDocument();
    expect(within(income).getByText('10')).toBeInTheDocument();
  });

  it('shows the summary counts and filters by severity without changing them', async () => {
    const fetchMock = serveAlerts();
    renderPanel();
    const severity = await screen.findByRole('group', { name: 'Severity' });
    expect(within(severity).getByRole('button', { name: /All 3/ })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(within(severity).getByTestId('severity-CRITICAL')).toHaveTextContent('Critical1');
    expect(within(severity).getByTestId('severity-WARNING')).toHaveTextContent('Warning1');
    expect(within(severity).getByTestId('severity-INFO')).toHaveTextContent('Info1');

    fireEvent.click(within(severity).getByTestId('severity-CRITICAL'));
    await waitFor(() => {
      expect(within(severity).getByTestId('severity-CRITICAL')).toHaveAttribute(
        'aria-pressed',
        'true',
      );
    });
    expect(fetchMock).toHaveBeenLastCalledWith(
      `${BASE}/alerts?horizon_days=30&income_certainty=CONFIRMED_ONLY&severity=CRITICAL`,
      expect.anything(),
    );
    expect(screen.getAllByRole('article')).toHaveLength(1);
    expect(screen.getByTestId('alerts-scope')).toHaveTextContent('Showing 1 of 3 alerts');
    expect(within(severity).getByTestId('severity-WARNING')).toHaveTextContent('Warning1');

    fireEvent.click(within(severity).getByRole('button', { name: /All 3/ }));
    await waitFor(() => {
      expect(screen.getAllByRole('article')).toHaveLength(3);
    });
  });

  it('filters by category and combines it with the severity filter', async () => {
    const fetchMock = serveAlerts();
    renderPanel();
    const categories = await screen.findByRole('group', { name: 'Category' });
    expect(within(categories).getAllByRole('button').map((b) => b.textContent)).toEqual([
      'All categories',
      'Cash shortfall1',
      'Overdue income1',
      'Budget pace1',
    ]);
    fireEvent.click(within(categories).getByRole('button', { name: /Budget pace/ }));
    await waitFor(() => {
      expect(screen.getAllByRole('article')).toHaveLength(1);
    });
    expect(fetchMock).toHaveBeenLastCalledWith(
      `${BASE}/alerts?horizon_days=30&income_certainty=CONFIRMED_ONLY&category=BUDGET_PACE`,
      expect.anything(),
    );

    fireEvent.click(screen.getByTestId('severity-INFO'));
    expect(await screen.findByTestId('alerts-empty')).toHaveTextContent(
      'No alerts match this filter.',
    );
    expect(fetchMock).toHaveBeenLastCalledWith(
      `${BASE}/alerts?horizon_days=30&income_certainty=CONFIRMED_ONLY&severity=INFO&category=BUDGET_PACE`,
      expect.anything(),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Show all alerts' }));
    await waitFor(() => {
      expect(screen.getAllByRole('article')).toHaveLength(3);
    });
    expect(fetchMock).toHaveBeenLastCalledWith(
      `${BASE}/alerts?horizon_days=30&income_certainty=CONFIRMED_ONLY`,
      expect.anything(),
    );
  });

  it('switches the horizon and the income certainty, keeping the filters', async () => {
    const fetchMock = serveAlerts();
    renderPanel();
    fireEvent.click(await screen.findByTestId('severity-WARNING'));
    await waitFor(() => {
      expect(screen.getAllByRole('article')).toHaveLength(1);
    });
    const horizon = screen.getByRole('group', { name: 'Horizon' });
    fireEvent.click(within(horizon).getByRole('button', { name: '90d' }));
    await waitFor(() => {
      expect(within(horizon).getByRole('button', { name: '90d' })).toHaveAttribute(
        'aria-pressed',
        'true',
      );
    });
    expect(fetchMock).toHaveBeenLastCalledWith(
      `${BASE}/alerts?horizon_days=90&income_certainty=CONFIRMED_ONLY&severity=WARNING`,
      expect.anything(),
    );
    expect(screen.queryByTestId('estimated-income-badge')).not.toBeInTheDocument();
    const certainty = screen.getByRole('group', { name: 'Income certainty' });
    fireEvent.click(within(certainty).getByRole('button', { name: 'Include estimated' }));
    expect(await screen.findByTestId('estimated-income-badge')).toHaveTextContent(
      /Includes estimated income/,
    );
    expect(fetchMock).toHaveBeenLastCalledWith(
      `${BASE}/alerts?horizon_days=90&income_certainty=INCLUDE_ESTIMATED&severity=WARNING`,
      expect.anything(),
    );
  });

  it('shows a clean empty state when there is nothing to flag', async () => {
    serveAlerts(alertsResponse({ alerts: [], filtered_count: 0, summary: alertsSummary([]) }));
    renderPanel();
    const empty = await screen.findByTestId('alerts-empty');
    expect(empty).toHaveTextContent('No alerts');
    expect(empty).toHaveTextContent('Nothing to flag through 14 Apr 2026');
    expect(screen.queryByRole('group', { name: 'Category' })).not.toBeInTheDocument();
    expect(screen.getByTestId('alerts-scope')).toHaveTextContent('Showing 0 of 0 alerts');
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
