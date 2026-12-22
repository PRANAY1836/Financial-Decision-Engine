import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AuthProvider } from '../auth/AuthProvider.tsx';
import type { PurchaseScenario } from '../lib/apiClient.ts';
import { fakeAuthGateway, TEST_SESSION } from '../test/fakeAuthGateway.ts';
import {
  EMI_TERMS,
  emiEvaluation,
  envelope,
  jsonResponse,
  purchaseScenario,
  sentJson,
  simulationResponse,
  type FetchFn,
} from '../test/fixtures.ts';
import { SimulatorPanel } from './SimulatorPanel.tsx';

const BASE = 'http://localhost:8000/api/v1';

type Handler = (url: string, init: RequestInit) => Response | undefined;

/** Saved scenarios are listed empty and every evaluation returns the default fixture. */
function routes(handler: Handler = () => undefined) {
  const fetchMock = vi.fn<FetchFn>((url, init) => {
    const handled = handler(url, init);
    if (handled) {
      return Promise.resolve(handled);
    }
    if (init.method === 'GET' && url.startsWith(`${BASE}/simulator/scenarios`)) {
      return Promise.resolve(jsonResponse(200, []));
    }
    return Promise.resolve(jsonResponse(200, simulationResponse()));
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
      <SimulatorPanel accessToken={TEST_SESSION.accessToken} />
    </AuthProvider>,
  );
}

function type(label: string, value: string) {
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
}

function simulate() {
  fireEvent.click(screen.getByRole('button', { name: 'Simulate' }));
}

describe('SimulatorPanel', () => {
  beforeEach(() => {
    vi.stubEnv('VITE_API_BASE_URL', 'http://localhost:8000');
    vi.stubEnv('TZ', 'UTC');
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-03-15T06:00:00Z'));
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it('simulates a cash purchase and shows the three plans side by side', async () => {
    const fetchMock = routes();
    renderPanel();
    expect(await screen.findByText('No saved scenarios yet.')).toBeInTheDocument();
    expect(screen.getByLabelText('Purchase date')).toHaveValue('2026-03-15');

    type('Price (₹)', '60,000');
    type('Purchase date', '2026-03-17');
    simulate();

    const cash = await screen.findByRole('region', { name: 'Cash now' });
    expect(sentJson(calls(fetchMock, 'POST', '/simulator/evaluate')[0]?.[1])).toEqual({
      purchase_amount_inr: '60000.00',
      target_date: '2026-03-17',
      income_certainty: 'CONFIRMED_ONLY',
    });
    expect(within(cash).getByText('Safe')).toBeInTheDocument();
    expect(within(cash).getByText('₹5,000.00')).toBeInTheDocument(); // Safe-to-Spend after
    expect(within(cash).getByText('₹15,000.00')).toBeInTheDocument(); // lowest U, 20 Mar
    expect(screen.getByTestId('baseline-summary')).toHaveTextContent('₹65,000.00');

    const delayed = screen.getByRole('region', { name: 'Delayed purchase' });
    expect(within(delayed).getByTestId('delayed-headline')).toHaveTextContent(
      'Safe on 17 Mar 2026: no need to wait',
    );
    const emi = screen.getByRole('region', { name: 'EMI' });
    expect(within(emi).getByText(/Compare with an EMI/)).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'EMI loan cost (full tenure)' })).toBeNull();

    fireEvent.click(screen.getByText('Show the numbers as a table'));
    const table = screen.getByRole('table', {
      name: 'Unencumbered cash without and with the purchase',
    });
    const rows = within(table).getAllByRole('row');
    expect(rows).toHaveLength(16); // header + 8 horizon days + 7 lookahead days
    expect(within(rows[3] as HTMLElement).getByText('₹95,000.00')).toBeInTheDocument();
    expect(within(rows[3] as HTMLElement).getByText('₹35,000.00')).toBeInTheDocument();
    expect(within(rows[9] as HTMLElement).getByText('Lookahead')).toBeInTheDocument();
  });

  it('keeps the full EMI loan apart from its bounded liquidity impact', async () => {
    const fetchMock = routes((url) =>
      url === `${BASE}/simulator/evaluate`
        ? jsonResponse(200, simulationResponse({ emi: emiEvaluation() }))
        : undefined,
    );
    renderPanel();
    type('Price (₹)', '60000');
    type('Purchase date', '2026-03-17');
    fireEvent.click(screen.getByLabelText('Compare with an EMI'));
    type('Tenure (months)', '6');
    type('Interest rate (% a year)', '15');
    type('Processing fee (₹, optional)', '500');
    simulate();

    const emi = await screen.findByRole('region', { name: 'EMI' });
    expect(sentJson(calls(fetchMock, 'POST', '/simulator/evaluate')[0]?.[1])).toMatchObject({
      emi: {
        mode: 'REDUCING_BALANCE',
        tenure_months: 6,
        annual_interest_rate_pct: '15',
        processing_fee_inr: '500.00',
        apply_gst_on_interest: false,
      },
    });
    expect(within(emi).getByText('₹500.00')).toBeInTheDocument(); // paid at purchase
    expect(within(emi).getByText('₹64,500.00')).toBeInTheDocument(); // Safe-to-Spend after
    expect(within(emi).getByTestId('emi-beyond-window')).toHaveTextContent(
      '6 instalments beyond your planning horizon',
    );

    const loan = screen.getByRole('region', { name: 'EMI loan cost (full tenure)' });
    expect(within(loan).getByText('₹2,652.17')).toBeInTheDocument(); // total interest
    expect(within(loan).getByText('₹63,152.17')).toBeInTheDocument(); // total you pay
    expect(within(loan).getByText('₹3,152.17')).toBeInTheDocument(); // extra over cash
    const schedule = within(loan).getByRole('table', { name: 'EMI amortisation schedule' });
    const rows = within(schedule).getAllByRole('row');
    expect(rows).toHaveLength(7);
    expect(within(schedule).getAllByText('Beyond horizon')).toHaveLength(6);
    expect(within(rows[6] as HTMLElement).getByText('₹10,442.02')).toBeInTheDocument();
    expect(within(schedule).queryByText('GST')).toBeNull();

    const compare = screen.getByRole('group', { name: 'Compare on the chart' });
    fireEvent.click(within(compare).getByRole('button', { name: 'EMI' }));
    expect(within(compare).getByRole('button', { name: 'EMI' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(screen.getByText(/with the EMI plan\./)).toBeInTheDocument();
    fireEvent.click(screen.getByText('Show the numbers as a table'));
    const chartTable = screen.getByRole('table', {
      name: 'Unencumbered cash without and with the purchase',
    });
    expect(within(chartTable).getByText('EMI (U)')).toBeInTheDocument();
    expect(within(chartTable).getAllByText('₹94,500.00')).toHaveLength(3); // 17-19 Mar
  });

  it('says when no day within the horizon is safe', async () => {
    const base = simulationResponse();
    routes((url) =>
      url === `${BASE}/simulator/evaluate`
        ? jsonResponse(
            200,
            simulationResponse({
              cash_now: { ...base.cash_now, status: 'SHORTFALL', causes_shortfall: true },
              delayed_purchase: {
                requested_date: '2026-03-17',
                earliest_safe_date: null,
                delay_days: null,
                impact: null,
              },
            }),
          )
        : undefined,
    );
    renderPanel();
    type('Price (₹)', '200000');
    simulate();

    const delayed = await screen.findByRole('region', { name: 'Delayed purchase' });
    expect(within(delayed).getByTestId('delayed-headline')).toHaveTextContent(
      'Not safe within horizon',
    );
    expect(within(delayed).getByText(/No day up to 22 Mar 2026/)).toBeInTheDocument();
    const cash = screen.getByRole('region', { name: 'Cash now' });
    expect(within(cash).getByText('Shortfall')).toBeInTheDocument();
    const compare = screen.getByRole('group', { name: 'Compare on the chart' });
    expect(within(compare).getByRole('button', { name: 'Delayed' })).toBeDisabled();
    expect(within(compare).getByRole('button', { name: 'EMI' })).toBeDisabled();
  });

  it('checks the form before calling the API', async () => {
    const fetchMock = routes();
    renderPanel();
    await screen.findByText('No saved scenarios yet.');
    type('Horizon (days)', '400');
    fireEvent.click(screen.getByLabelText('Compare with an EMI'));
    type('Tenure (months)', '121');
    type('Interest rate (% a year)', '100.5');
    simulate();

    expect(await screen.findByText(/Enter a price above zero/)).toBeInTheDocument();
    expect(screen.getByText(/Enter 1 to 365 days/)).toBeInTheDocument();
    expect(screen.getByText('Enter a tenure from 1 to 120 months.')).toBeInTheDocument();
    expect(screen.getByText(/Enter a yearly rate from 0 to 100/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Save scenario' }));
    expect(await screen.findByText(/Name the purchase to save it/)).toBeInTheDocument();
    expect(calls(fetchMock, 'POST', '/simulator/evaluate')).toHaveLength(0);
    expect(calls(fetchMock, 'POST', '/simulator/scenarios')).toHaveLength(0);
  });

  it('counts estimated income only when asked, with a caution badge', async () => {
    const fetchMock = routes((url) =>
      url === `${BASE}/simulator/evaluate`
        ? jsonResponse(
            200,
            simulationResponse({
              income_certainty: 'INCLUDE_ESTIMATED',
              includes_estimated_income: true,
            }),
          )
        : undefined,
    );
    renderPanel();
    const certainty = screen.getByRole('group', { name: 'Income certainty' });
    expect(within(certainty).getByRole('button', { name: 'Confirmed only' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(screen.queryByTestId('estimated-income-caution')).toBeNull();

    fireEvent.click(within(certainty).getByRole('button', { name: 'Include estimated' }));
    expect(screen.getByTestId('estimated-income-caution')).toHaveTextContent(/may not arrive/);
    type('Price (₹)', '60000');
    simulate();

    expect(await screen.findByTestId('results-estimated-income')).toBeInTheDocument();
    expect(sentJson(calls(fetchMock, 'POST', '/simulator/evaluate')[0]?.[1])).toMatchObject({
      income_certainty: 'INCLUDE_ESTIMATED',
    });
  });

  it('shows an out-of-range purchase date on the date field', async () => {
    const message =
      'target_date must be between 2026-03-15 (today) and 2026-03-22 ' +
      '(the end of the 7-day horizon).';
    routes((url) =>
      url === `${BASE}/simulator/evaluate`
        ? jsonResponse(422, envelope('TARGET_DATE_OUT_OF_RANGE', message))
        : undefined,
    );
    renderPanel();
    type('Price (₹)', '60000');
    type('Purchase date', '2026-05-01');
    simulate();

    expect(await screen.findByText(message)).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Cash now' })).toBeNull();
  });

  it('saves, re-evaluates, archives and shows archived scenarios', async () => {
    let saved: PurchaseScenario[] = [purchaseScenario()];
    const fetchMock = routes((url, init) => {
      if (init.method === 'GET' && url.startsWith(`${BASE}/simulator/scenarios`)) {
        const archived = url.endsWith('include_archived=true');
        return jsonResponse(
          200,
          saved.filter((scenario) => archived || !scenario.is_archived),
        );
      }
      if (url === `${BASE}/simulator/scenarios`) {
        const created = purchaseScenario({
          id: 'scn-2',
          title: 'Phone',
          purchase_amount_inr: '25000.00',
          target_date: '2026-03-15',
          created_at: '2026-03-15T06:05:00Z',
          updated_at: '2026-03-15T06:05:00Z',
        });
        saved = [created, ...saved];
        return jsonResponse(201, created);
      }
      if (url === `${BASE}/simulator/scenarios/scn-1/evaluate`) {
        return jsonResponse(200, simulationResponse({ scenario_id: 'scn-1' }));
      }
      if (url === `${BASE}/simulator/scenarios/scn-1/archive`) {
        saved = saved.map((scenario) =>
          scenario.id === 'scn-1' ? { ...scenario, is_archived: true } : scenario,
        );
        return jsonResponse(200, { ...purchaseScenario(), is_archived: true });
      }
      return undefined;
    });
    renderPanel();
    const laptop = await screen.findByRole('listitem', { name: 'Laptop' });
    expect(
      within(laptop).getByText(/₹60,000.00 on 17 Mar 2026 · 7-day horizon/),
    ).toBeInTheDocument();
    expect(within(laptop).getByText(/cash only/)).toBeInTheDocument();

    type('What are you buying?', 'Phone');
    type('Price (₹)', '25000');
    fireEvent.click(screen.getByRole('button', { name: 'Save scenario' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Saved “Phone”.');
    expect(sentJson(calls(fetchMock, 'POST', '/simulator/scenarios')[0]?.[1])).toEqual({
      title: 'Phone',
      purchase_amount_inr: '25000.00',
      target_date: '2026-03-15',
      income_certainty: 'CONFIRMED_ONLY',
    });
    expect(await screen.findByRole('listitem', { name: 'Phone' })).toBeInTheDocument();

    fireEvent.click(within(laptop).getByRole('button', { name: 'Re-evaluate' }));
    expect(await screen.findByRole('heading', { name: 'Results: Laptop' })).toBeInTheDocument();
    expect(calls(fetchMock, 'POST', '/simulator/scenarios/scn-1/evaluate')).toHaveLength(1);

    fireEvent.click(
      within(screen.getByRole('listitem', { name: 'Laptop' })).getByRole('button', {
        name: 'Archive',
      }),
    );
    await waitFor(() => {
      expect(screen.queryByRole('listitem', { name: 'Laptop' })).toBeNull();
    });
    expect(calls(fetchMock, 'POST', '/simulator/scenarios/scn-1/archive')).toHaveLength(1);

    fireEvent.click(screen.getByLabelText('Show archived'));
    const archived = await screen.findByRole('listitem', { name: 'Laptop' });
    expect(within(archived).getByText('Archived')).toBeInTheDocument();
    expect(within(archived).queryByRole('button', { name: 'Archive' })).toBeNull();
    expect(calls(fetchMock, 'GET', '/simulator/scenarios?include_archived=true')).toHaveLength(1);
  });

  it('loads a saved EMI scenario back into the form', async () => {
    routes((url, init) =>
      init.method === 'GET' && url === `${BASE}/simulator/scenarios`
        ? jsonResponse(200, [
            purchaseScenario({
              emi: EMI_TERMS,
              horizon_days: 30,
              income_certainty: 'INCLUDE_ESTIMATED',
              notes: 'Diwali sale',
            }),
          ])
        : undefined,
    );
    renderPanel();
    const laptop = await screen.findByRole('listitem', { name: 'Laptop' });
    expect(
      within(laptop).getByText(/EMI: Reducing balance, 6 months at 15.000%/),
    ).toBeInTheDocument();
    expect(within(laptop).getByText('Diwali sale')).toBeInTheDocument();

    fireEvent.click(within(laptop).getByRole('button', { name: 'Load into form' }));
    expect(screen.getByRole('status')).toHaveTextContent('Loaded “Laptop” into the form.');
    expect(screen.getByLabelText('What are you buying?')).toHaveValue('Laptop');
    expect(screen.getByLabelText('Price (₹)')).toHaveValue('60000.00');
    expect(screen.getByLabelText('Purchase date')).toHaveValue('2026-03-17');
    expect(screen.getByLabelText('Horizon (days)')).toHaveValue('30');
    expect(screen.getByLabelText('Compare with an EMI')).toBeChecked();
    expect(screen.getByLabelText('Tenure (months)')).toHaveValue('6');
    expect(screen.getByLabelText('Interest rate (% a year)')).toHaveValue('15.000');
    expect(screen.getByLabelText('Processing fee (₹, optional)')).toHaveValue('500.00');
    expect(screen.getByTestId('estimated-income-caution')).toBeInTheDocument();
  });

  it('shows the API error when a saved scenario cannot be evaluated any more', async () => {
    const message =
      'target_date must be between 2026-03-18 (today) and 2026-03-25 ' +
      '(the end of the 7-day horizon).';
    routes((url, init) => {
      if (init.method === 'GET') {
        return jsonResponse(200, [purchaseScenario()]);
      }
      return url.endsWith('/evaluate')
        ? jsonResponse(422, envelope('TARGET_DATE_OUT_OF_RANGE', message))
        : undefined;
    });
    renderPanel();
    const laptop = await screen.findByRole('listitem', { name: 'Laptop' });
    fireEvent.click(within(laptop).getByRole('button', { name: 'Re-evaluate' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(message);
  });

  it('replaces the panel while the account is being deleted', async () => {
    routes(() =>
      jsonResponse(403, envelope('ACCOUNT_DELETION_IN_PROGRESS', 'Deletion in progress')),
    );
    renderPanel();
    expect(await screen.findByText('Account deletion in progress')).toBeInTheDocument();
    expect(screen.queryByRole('form', { name: 'Purchase to simulate' })).toBeNull();
  });

  it('fills the price from a quick-amount chip and shows the before-vs-after impact', async () => {
    const fetchMock = routes();
    renderPanel();

    expect(screen.getByText('See the impact before you spend')).toBeInTheDocument();
    for (const [label, value] of [
      ['₹1,000', '1000'],
      ['₹5,000', '5000'],
      ['₹15,000', '15000'],
      ['₹50,000', '50000'],
    ] as const) {
      fireEvent.click(screen.getByRole('button', { name: `Set price to ${label}` }));
      expect(screen.getByLabelText('Price (₹)')).toHaveValue(value);
    }
    expect(screen.getByRole('button', { name: 'Set price to ₹50,000' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: 'Set price to ₹1,000' })).toHaveAttribute('aria-pressed', 'false');

    type('Purchase date', '2026-03-17');
    simulate();
    expect(await screen.findByTestId('impact-comparison')).toBeInTheDocument();
    expect(screen.getByTestId('impact-delta')).toHaveTextContent('-₹60,000.00');
    expect(screen.queryByText('See the impact before you spend')).not.toBeInTheDocument();
    expect(calls(fetchMock, 'POST', '/simulator/evaluate')).toHaveLength(1);
  });
});
