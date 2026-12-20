import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError, fetchSts } from './apiClient.ts';
import { chartRows, formatDay, formatShortDay, warningLines } from './stsView.ts';
import { envelope, jsonResponse, stsPoint, stsResponse, type FetchFn } from '../test/fixtures.ts';

const TOKEN = 'token-xyz';
const BASE = 'http://localhost:8000/api/v1';

function mockFetch(status: number, body: unknown) {
  const fetchMock = vi.fn<FetchFn>(() => Promise.resolve(jsonResponse(status, body)));
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

describe('Safe-to-Spend API client', () => {
  beforeEach(() => {
    vi.stubEnv('VITE_API_BASE_URL', 'http://localhost:8000');
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('fetches /sts with the bearer token and no query by default', async () => {
    const fetchMock = mockFetch(200, stsResponse());
    const sts = await fetchSts(TOKEN);
    const [url, init] = fetchMock.mock.calls[0] ?? [];
    expect(url).toBe(`${BASE}/sts`);
    expect(init?.method).toBe('GET');
    expect((init?.headers as Record<string, string>).Authorization).toBe(`Bearer ${TOKEN}`);
    expect(sts.safe_to_spend_inr).toBe('22400.00');
    expect(sts.daily_curve).toHaveLength(8);
    expect(sts.lookahead_curve).toHaveLength(7);
  });

  it('sends the scenario as query parameters', async () => {
    const fetchMock = mockFetch(200, stsResponse());
    await fetchSts(TOKEN, {
      horizonDays: 90,
      incomeCertainty: 'INCLUDE_ESTIMATED',
      safetyBufferInr: '2500.00',
    });
    expect(fetchMock.mock.calls[0]?.[0]).toBe(
      `${BASE}/sts?horizon_days=90&income_certainty=INCLUDE_ESTIMATED&safety_buffer_inr=2500.00`,
    );
  });

  it('accepts negative and very large projected amounts', async () => {
    mockFetch(
      200,
      stsResponse({
        min_unencumbered_balance_inr: '-12500.50',
        current_liquid_balance_inr: '1999999999999.99',
      }),
    );
    const sts = await fetchSts(TOKEN);
    expect(sts.min_unencumbered_balance_inr).toBe('-12500.50');
  });

  it.each([
    ['a float amount', { safe_to_spend_inr: 22400 }],
    ['a three-decimal amount', { safe_to_spend_inr: '1.005' }],
    ['a non-UTC as_of', { as_of: '2026-03-15T11:30:00+05:30' }],
    ['an unknown certainty', { income_certainty: 'EVERYTHING' }],
    ['an empty daily curve', { daily_curve: [] }],
    ['a bad curve point', { daily_curve: [stsPoint('2026-03-15', '1.0')] }],
    ['a missing cliff', { horizon_cliff: null }],
    ['an unknown driver kind', { binding_drivers: [{ kind: 'LOAN' }] }],
    ['a negative warning count', { warnings_summary: { missing_snapshot_count: -1 } }],
  ])('rejects a response with %s', async (_label, override) => {
    mockFetch(200, { ...stsResponse(), ...override });
    await expect(fetchSts(TOKEN)).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
  });

  it('surfaces API errors such as 403 ACCOUNT_DELETION_IN_PROGRESS', async () => {
    mockFetch(403, envelope('ACCOUNT_DELETION_IN_PROGRESS', 'Deletion in progress'));
    const error: unknown = await fetchSts(TOKEN).catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 403, code: 'ACCOUNT_DELETION_IN_PROGRESS' });
  });
});

describe('Safe-to-Spend view helpers', () => {
  it('keeps the exact strings for display and uses numbers only for plotting', () => {
    const rows = chartRows(stsResponse());
    expect(rows).toHaveLength(15);
    expect(rows[5]).toEqual({
      date: '2026-03-20',
      liquid: 28400,
      unencumbered: 23400,
      liquidInr: '28400.00',
      unencumberedInr: '23400.00',
      lookahead: false,
    });
    expect(rows[8]?.lookahead).toBe(true);
  });

  it('formats calendar dates without a timezone shift', () => {
    expect(formatDay('2026-03-20')).toBe('20 Mar 2026');
    expect(formatShortDay('2027-01-01')).toBe('1 Jan');
  });

  it('lists only the non-zero warnings', () => {
    expect(warningLines(stsResponse())).toEqual([
      '1 account(s) have no balance snapshot yet',
    ]);
    const none = stsResponse({
      warnings_summary: { ...stsResponse().warnings_summary, missing_snapshot_count: 0 },
    });
    expect(warningLines(none)).toEqual([]);
  });
});
