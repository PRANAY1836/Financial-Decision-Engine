import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  ApiError,
  archiveScenario,
  createScenario,
  evaluatePurchase,
  evaluateScenario,
  listScenarios,
  type PurchaseScenario,
  type SimulationRequest,
  type SimulationResponse,
} from './apiClient.ts';
import {
  EMI_TERMS,
  emiEvaluation,
  envelope,
  jsonResponse,
  purchaseScenario,
  sentJson,
  simPoint,
  simulationResponse,
  type FetchFn,
} from '../test/fixtures.ts';

const TOKEN = 'token-xyz';
const BASE = 'http://localhost:8000/api/v1';

const REQUEST: SimulationRequest = {
  purchase_amount_inr: '60000.00',
  target_date: '2026-03-17',
  income_certainty: 'CONFIRMED_ONLY',
  emi: {
    mode: 'REDUCING_BALANCE',
    tenure_months: 6,
    annual_interest_rate_pct: '15',
    processing_fee_inr: '500.00',
    apply_gst_on_interest: false,
  },
};

function mockFetch(status: number, body: unknown) {
  const fetchMock = vi.fn<FetchFn>(() => Promise.resolve(jsonResponse(status, body)));
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

/** Writes a field the types forbid, to build a malformed response. */
function set(target: object, key: string, value: unknown) {
  (target as Record<string, unknown>)[key] = value;
}

function broken(mutate: (body: SimulationResponse) => void): unknown {
  const body = structuredClone(simulationResponse({ emi: emiEvaluation() }));
  mutate(body);
  return body;
}

function brokenScenario(mutate: (body: PurchaseScenario) => void): unknown {
  const body = structuredClone(purchaseScenario({ emi: EMI_TERMS }));
  mutate(body);
  return body;
}

describe('Purchase simulator API client', () => {
  beforeEach(() => {
    vi.stubEnv('VITE_API_BASE_URL', 'http://localhost:8000');
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('posts the purchase to /simulator/evaluate and returns every plan', async () => {
    const fetchMock = mockFetch(200, simulationResponse({ emi: emiEvaluation() }));
    const simulation = await evaluatePurchase(TOKEN, REQUEST);
    const [url, init] = fetchMock.mock.calls[0] ?? [];
    expect(url).toBe(`${BASE}/simulator/evaluate`);
    expect(init?.method).toBe('POST');
    expect((init?.headers as Record<string, string>).Authorization).toBe(`Bearer ${TOKEN}`);
    expect(sentJson(init)).toEqual(REQUEST);
    expect(simulation.baseline.safe_to_spend_inr).toBe('65000.00');
    expect(simulation.cash_now.post_purchase_sts_inr).toBe('5000.00');
    expect(simulation.delayed_purchase.delay_days).toBe(0);
    expect(simulation.emi?.loan.schedule.map((row) => row.installment_inr)).toEqual([
      '10442.03',
      '10442.03',
      '10442.03',
      '10442.03',
      '10442.03',
      '10442.02',
    ]);
    expect(simulation.emi?.liquidity.installments_beyond_window_count).toBe(6);
  });

  it('accepts a plan with no safe date, no EMI and very negative troughs', async () => {
    const base = simulationResponse();
    mockFetch(
      200,
      simulationResponse({
        cash_now: {
          ...base.cash_now,
          status: 'SHORTFALL',
          causes_shortfall: true,
          min_liquid_balance_inr: '-1999999999999.99',
        },
        delayed_purchase: {
          requested_date: '2026-03-17',
          earliest_safe_date: null,
          delay_days: null,
          impact: null,
        },
      }),
    );
    const simulation = await evaluatePurchase(TOKEN, REQUEST);
    expect(simulation.delayed_purchase.impact).toBeNull();
    expect(simulation.cash_now.min_liquid_balance_inr).toBe('-1999999999999.99');
    expect(simulation.emi).toBeNull();
  });

  it.each([
    [
      'a float purchase amount',
      broken((body) => {
        set(body, 'purchase_amount_inr', 60000);
      }),
    ],
    [
      'a non-UTC as_of',
      broken((body) => {
        body.as_of = '2026-03-15T11:30:00+05:30';
      }),
    ],
    [
      'an unknown status',
      broken((body) => {
        set(body.cash_now, 'status', 'RISKY');
      }),
    ],
    [
      'a three-decimal trough',
      broken((body) => {
        body.baseline.daily_curve[0] = simPoint('2026-03-15', '1.005', '1.00');
      }),
    ],
    [
      'an empty daily curve',
      broken((body) => {
        body.baseline.daily_curve = [];
      }),
    ],
    [
      'a safe date without its impact',
      broken((body) => {
        body.delayed_purchase.impact = null;
      }),
    ],
    [
      'a delay without a safe date',
      broken((body) => {
        body.delayed_purchase.earliest_safe_date = null;
      }),
    ],
    [
      'an unknown instalment window',
      broken((body) => {
        const first = body.emi?.loan.schedule[0];
        if (first) {
          set(first, 'window', 'LATER');
        }
      }),
    ],
    [
      'a schedule shorter than its count',
      broken((body) => {
        body.emi?.loan.schedule.pop();
      }),
    ],
    [
      'a rate without three decimals',
      broken((body) => {
        if (body.emi) {
          body.emi.terms.annual_interest_rate_pct = '15.50';
        }
      }),
    ],
    [
      'a 121-month tenure',
      broken((body) => {
        if (body.emi) {
          body.emi.terms.tenure_months = 121;
        }
      }),
    ],
    [
      'a negative instalment count',
      broken((body) => {
        if (body.emi) {
          body.emi.liquidity.installments_beyond_window_count = -1;
        }
      }),
    ],
  ])('rejects a simulation with %s', async (_label, body) => {
    mockFetch(200, body);
    await expect(evaluatePurchase(TOKEN, REQUEST)).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });

  it('lists saved scenarios, asking for archived ones only when told to', async () => {
    const fetchMock = mockFetch(200, [
      purchaseScenario(),
      purchaseScenario({ id: 'scn-2', emi: EMI_TERMS, is_archived: true, notes: 'Diwali' }),
    ]);
    const scenarios = await listScenarios(TOKEN);
    expect(fetchMock.mock.calls[0]?.[0]).toBe(`${BASE}/simulator/scenarios`);
    expect(fetchMock.mock.calls[0]?.[1].method).toBe('GET');
    expect(scenarios.map((scenario) => scenario.id)).toEqual(['scn-1', 'scn-2']);
    expect(scenarios[1]?.emi?.annual_interest_rate_pct).toBe('15.000');
    await listScenarios(TOKEN, { includeArchived: true });
    expect(fetchMock.mock.calls[1]?.[0]).toBe(`${BASE}/simulator/scenarios?include_archived=true`);
  });

  it('saves a scenario with its title and inputs', async () => {
    const fetchMock = mockFetch(201, purchaseScenario({ emi: EMI_TERMS }));
    const body = { title: 'Laptop', ...REQUEST };
    const saved = await createScenario(TOKEN, body);
    const [url, init] = fetchMock.mock.calls[0] ?? [];
    expect(url).toBe(`${BASE}/simulator/scenarios`);
    expect(init?.method).toBe('POST');
    expect(sentJson(init)).toEqual(body);
    expect(saved.emi?.processing_fee_inr).toBe('500.00');
  });

  it('re-evaluates and archives a saved scenario by its encoded id', async () => {
    let fetchMock = mockFetch(200, simulationResponse({ scenario_id: 'scn/1' }));
    const simulation = await evaluateScenario(TOKEN, 'scn/1');
    let [url, init] = fetchMock.mock.calls[0] ?? [];
    expect(url).toBe(`${BASE}/simulator/scenarios/scn%2F1/evaluate`);
    expect(init?.method).toBe('POST');
    expect(init?.body).toBeUndefined();
    expect(simulation.scenario_id).toBe('scn/1');

    fetchMock = mockFetch(200, purchaseScenario({ is_archived: true }));
    const archived = await archiveScenario(TOKEN, 'scn-1');
    [url, init] = fetchMock.mock.calls[0] ?? [];
    expect(url).toBe(`${BASE}/simulator/scenarios/scn-1/archive`);
    expect(init?.method).toBe('POST');
    expect(archived.is_archived).toBe(true);
  });

  it.each([
    [
      'a timestamp without Z',
      brokenScenario((body) => {
        body.created_at = '2026-03-15T06:00:00+00:00';
      }),
    ],
    [
      'a one-decimal price',
      brokenScenario((body) => {
        body.purchase_amount_inr = '60000.0';
      }),
    ],
    [
      'an unknown EMI mode',
      brokenScenario((body) => {
        if (body.emi) {
          set(body.emi, 'mode', 'BALLOON');
        }
      }),
    ],
    [
      'numeric notes',
      brokenScenario((body) => {
        set(body, 'notes', 42);
      }),
    ],
    [
      'an unknown certainty',
      brokenScenario((body) => {
        set(body, 'income_certainty', 'EVERYTHING');
      }),
    ],
  ])('rejects a scenario with %s', async (_label, body) => {
    mockFetch(200, [body]);
    await expect(listScenarios(TOKEN)).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    mockFetch(201, body);
    await expect(createScenario(TOKEN, { title: 'Laptop', ...REQUEST })).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });

  it('surfaces 422 TARGET_DATE_OUT_OF_RANGE and 403 ACCOUNT_DELETION_IN_PROGRESS', async () => {
    mockFetch(422, envelope('TARGET_DATE_OUT_OF_RANGE', 'target_date must be between ...'));
    const outOfRange: unknown = await evaluatePurchase(TOKEN, REQUEST).catch(
      (caught: unknown) => caught,
    );
    expect(outOfRange).toBeInstanceOf(ApiError);
    expect(outOfRange).toMatchObject({ status: 422, code: 'TARGET_DATE_OUT_OF_RANGE' });

    mockFetch(403, envelope('ACCOUNT_DELETION_IN_PROGRESS', 'Deletion in progress'));
    await expect(listScenarios(TOKEN)).rejects.toMatchObject({
      status: 403,
      code: 'ACCOUNT_DELETION_IN_PROGRESS',
    });
  });
});
