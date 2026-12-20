import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError, fetchAlerts, type FinancialAlert } from './apiClient.ts';
import {
  alertsResponse,
  BUDGET_ALERT,
  envelope,
  jsonResponse,
  SHORTFALL_ALERT,
  type FetchFn,
} from '../test/fixtures.ts';

const TOKEN = 'token-xyz';
const BASE = 'http://localhost:8000/api/v1';

function mockFetch(status: number, body: unknown) {
  const fetchMock = vi.fn<FetchFn>(() => Promise.resolve(jsonResponse(status, body)));
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

function withEvidence(kind: string, value: unknown) {
  const alert = { ...BUDGET_ALERT, evidence: [{ key: 'x', kind, value }] };
  return { alerts: [alert], filtered_count: 1 };
}

describe('Alerts API client', () => {
  beforeEach(() => {
    vi.stubEnv('VITE_API_BASE_URL', 'http://localhost:8000');
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('fetches /alerts with the bearer token and no query by default', async () => {
    const fetchMock = mockFetch(200, alertsResponse());
    const body = await fetchAlerts(TOKEN);
    const [url, init] = fetchMock.mock.calls[0] ?? [];
    expect(url).toBe(`${BASE}/alerts`);
    expect(init?.method).toBe('GET');
    expect((init?.headers as Record<string, string>).Authorization).toBe(`Bearer ${TOKEN}`);
    expect(body.summary.total_count).toBe(3);
    expect(body.summary.by_category.SHORTFALL).toBe(1);
    expect(body.alerts.map((a) => a.severity)).toEqual(['CRITICAL', 'WARNING', 'INFO']);
  });

  it('sends the scenario and the filters as query parameters', async () => {
    const fetchMock = mockFetch(
      200,
      alertsResponse({
        severity_filter: 'WARNING',
        category_filter: 'BUDGET_PACE',
        alerts: [BUDGET_ALERT],
        filtered_count: 1,
      }),
    );
    await fetchAlerts(TOKEN, {
      horizonDays: 90,
      incomeCertainty: 'INCLUDE_ESTIMATED',
      severity: 'WARNING',
      category: 'BUDGET_PACE',
    });
    expect(fetchMock.mock.calls[0]?.[0]).toBe(
      `${BASE}/alerts?horizon_days=90&income_certainty=INCLUDE_ESTIMATED&severity=WARNING&category=BUDGET_PACE`,
    );
  });

  it('accepts null evidence values, null dates and negative amounts', async () => {
    const stale: FinancialAlert = {
      ...SHORTFALL_ALERT,
      category: 'STALE_SNAPSHOT',
      severity: 'WARNING',
      relevant_date: null,
      amount_inr: null,
      evidence: [
        { key: 'snapshot_age_days', kind: 'INT', value: null },
        { key: 'missing_snapshot', kind: 'BOOL', value: true },
        { key: 'anchor_snapshot_id', kind: 'ID', value: null },
      ],
    };
    mockFetch(200, alertsResponse({ alerts: [SHORTFALL_ALERT, stale], filtered_count: 2 }));
    const body = await fetchAlerts(TOKEN);
    expect(body.alerts[1]?.evidence[0]?.value).toBeNull();
    expect(body.alerts[0]?.evidence[0]?.value).toBe('-4900.00');
  });

  it.each([
    ['a float amount', { safety_buffer_inr: 1000 }],
    ['a non-UTC as_of', { as_of: '2026-03-15T11:30:00+05:30' }],
    ['an unknown certainty', { income_certainty: 'EVERYTHING' }],
    ['an unknown severity filter', { severity_filter: 'LOW' }],
    ['an unknown category filter', { category_filter: 'NOPE' }],
    ['a filtered count that disagrees', { filtered_count: 7 }],
    ['a negative summary count', { summary: { ...alertsResponse().summary, info_count: -1 } }],
    [
      'a summary without every category',
      { summary: { ...alertsResponse().summary, by_category: { SHORTFALL: 1 } } },
    ],
    ['an unknown alert severity', { alerts: [{ ...SHORTFALL_ALERT, severity: 'LOW' }] }],
    ['an unknown alert category', { alerts: [{ ...SHORTFALL_ALERT, category: 'NOPE' }] }],
    ['a float alert amount', { alerts: [{ ...SHORTFALL_ALERT, amount_inr: 4900 }] }],
    ['an unknown evidence kind', withEvidence('MONEY', '1.00')],
    ['an INR value as a number', withEvidence('INR', 12.5)],
    ['a three-decimal percentage', withEvidence('PERCENT', '50.005')],
    ['an INT value as a string', withEvidence('INT', '15')],
    ['a fractional INT value', withEvidence('INT', 1.5)],
    ['a malformed month', withEvidence('MONTH', '2026-3')],
    ['a malformed date', withEvidence('DATE', '15/03/2026')],
    ['a malformed id', withEvidence('ID', 'not-a-uuid')],
    ['a BOOL value as a string', withEvidence('BOOL', 'true')],
  ])('rejects a response with %s', async (_label, override) => {
    mockFetch(200, { ...alertsResponse(), ...override });
    await expect(fetchAlerts(TOKEN)).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
  });

  it('surfaces API errors such as 403 ACCOUNT_DELETION_IN_PROGRESS', async () => {
    mockFetch(403, envelope('ACCOUNT_DELETION_IN_PROGRESS', 'Deletion in progress'));
    const error: unknown = await fetchAlerts(TOKEN).catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 403, code: 'ACCOUNT_DELETION_IN_PROGRESS' });
  });

  it('surfaces 422 VALIDATION_ERROR', async () => {
    mockFetch(422, envelope('VALIDATION_ERROR', 'Invalid query'));
    await expect(fetchAlerts(TOKEN, { horizonDays: 999 })).rejects.toMatchObject({
      status: 422,
      code: 'VALIDATION_ERROR',
    });
  });
});
