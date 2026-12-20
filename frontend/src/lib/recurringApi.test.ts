import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  ApiError,
  createOccurrence,
  createRecurringRule,
  deleteBudget,
  getMatchCandidates,
  listBudgets,
  listOccurrences,
  listRecurringRules,
  setBudget,
  SETTLEMENT_DATE_IN_FUTURE,
  settleManually,
  settleWithTransaction,
  skipOccurrence,
  updateRecurringRule,
} from './apiClient.ts';
import { describeApiError } from './apiErrors.ts';
import {
  budget,
  envelope,
  jsonResponse,
  matchCandidate,
  occurrence,
  recurringRule,
  ruleWrite,
  sentJson,
  type FetchFn,
} from '../test/fixtures.ts';

const TOKEN = 'token-xyz';
const BASE = 'http://localhost:8000/api/v1';

function mockFetch(status: number, body: unknown) {
  const fetchMock = vi.fn<FetchFn>(() => Promise.resolve(jsonResponse(status, body)));
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

function call(fetchMock: ReturnType<typeof mockFetch>, index = 0) {
  const [url, init] = fetchMock.mock.calls[index] ?? [];
  return {
    url,
    method: init?.method,
    headers: init?.headers as Record<string, string> | undefined,
    body: sentJson(init),
  };
}

describe('budgets, recurring rules and occurrences API client', () => {
  beforeEach(() => {
    vi.stubEnv('VITE_API_BASE_URL', 'http://localhost:8000');
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('lists budgets for a month and validates the money strings', async () => {
    const fetchMock = mockFetch(200, [
      budget(),
      budget({
        id: 'bud-2',
        spent_inr: '-20.00',
        remaining_inr: '12020.00',
        utilization_pct: '-0.17',
      }),
    ]);
    const listed = await listBudgets(TOKEN, '2026-12');
    expect(listed.map((b) => b.id)).toEqual(['bud-1', 'bud-2']);
    expect(call(fetchMock)).toMatchObject({
      url: `${BASE}/budgets?month=2026-12`,
      method: 'GET',
      headers: { Authorization: `Bearer ${TOKEN}` },
    });

    mockFetch(200, [budget({ spent_inr: 3000.5 as unknown as string })]);
    await expect(listBudgets(TOKEN, '2026-12')).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
  });

  it('puts and deletes budgets', async () => {
    const putMock = mockFetch(200, budget({ limit_inr: '9000.00' }));
    expect((await setBudget(TOKEN, 'cat 1', '2026-12', '9000.00')).limit_inr).toBe('9000.00');
    expect(call(putMock)).toMatchObject({
      url: `${BASE}/budgets/cat%201/2026-12`,
      method: 'PUT',
      body: { limit_inr: '9000.00' },
    });

    const deleteMock = vi.fn<FetchFn>(() => Promise.resolve(new Response(null, { status: 204 })));
    vi.stubGlobal('fetch', deleteMock);
    await expect(deleteBudget(TOKEN, 'bud-1')).resolves.toBeUndefined();
    expect(call(deleteMock)).toMatchObject({ url: `${BASE}/budgets/bud-1`, method: 'DELETE' });
  });

  it('creates, lists and updates recurring rules', async () => {
    let fetchMock = mockFetch(201, ruleWrite());
    const created = await createRecurringRule(TOKEN, {
      account_id: 'acc-1',
      title: 'Rent',
      rule_type: 'EXPENSE',
      amount_inr: '25000.00',
      cadence: 'MONTHLY',
      anchor_date: '2026-01-31',
    });
    expect(created.materialized).toEqual({ created: 13, updated: 0, skipped: 0 });
    expect(call(fetchMock)).toMatchObject({ url: `${BASE}/recurring-rules`, method: 'POST' });

    fetchMock = mockFetch(200, [recurringRule(), recurringRule({ id: 'rule-2', is_active: false })]);
    await listRecurringRules(TOKEN, { includeInactive: true });
    expect(call(fetchMock).url).toBe(`${BASE}/recurring-rules?include_inactive=true`);

    fetchMock = mockFetch(
      200,
      ruleWrite({ is_active: false, materialized: { created: 0, updated: 0, skipped: 9 } }),
    );
    const updated = await updateRecurringRule(TOKEN, 'rule-1', { is_active: false });
    expect(updated.materialized.skipped).toBe(9);
    expect(call(fetchMock)).toMatchObject({
      url: `${BASE}/recurring-rules/rule-1`,
      method: 'PATCH',
      body: { is_active: false },
    });

    mockFetch(201, recurringRule()); // no materialization summary
    await expect(
      createRecurringRule(TOKEN, {
        account_id: 'acc-1',
        title: 'x',
        rule_type: 'EXPENSE',
        amount_inr: '1.00',
        cadence: 'WEEKLY',
        anchor_date: '2026-01-01',
      }),
    ).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
  });

  it('lists occurrences with every filter and creates one-offs', async () => {
    let fetchMock = mockFetch(200, [occurrence(), occurrence({ id: 'occ-2', is_overdue: true })]);
    await listOccurrences(TOKEN, {
      fromDate: '2026-12-01',
      toDate: '2027-01-31',
      status: 'PENDING',
      occurrenceType: 'INCOME',
      accountId: 'acc-1',
      ruleId: 'rule-1',
      limit: 200,
      offset: 10,
    });
    expect(call(fetchMock).url).toBe(
      `${BASE}/occurrences?from_date=2026-12-01&to_date=2027-01-31&status=PENDING` +
        '&occurrence_type=INCOME&account_id=acc-1&rule_id=rule-1&limit=200&offset=10',
    );

    fetchMock = mockFetch(201, occurrence({ rule_id: null }));
    await createOccurrence(TOKEN, {
      account_id: 'acc-1',
      title: 'Insurance',
      occurrence_type: 'EXPENSE',
      expected_date: '2026-12-20',
      expected_amount_inr: '12000.00',
    });
    expect(call(fetchMock)).toMatchObject({ url: `${BASE}/occurrences`, method: 'POST' });

    mockFetch(200, [occurrence({ is_overdue: 'no' as unknown as boolean })]);
    await expect(listOccurrences(TOKEN)).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
  });

  it('fetches scored match candidates and settles', async () => {
    let fetchMock = mockFetch(200, [matchCandidate(), matchCandidate({ score: 41, band: 'LOW' })]);
    const candidates = await getMatchCandidates(TOKEN, 'occ-1');
    expect(candidates.map((c) => c.band)).toEqual(['HIGH', 'LOW']);
    expect(call(fetchMock).url).toBe(`${BASE}/occurrences/occ-1/match-candidates`);

    fetchMock = mockFetch(
      200,
      occurrence({
        status: 'SETTLED_WITH_TXN',
        matched_transaction_id: 'txn-9',
        settled_date: '2026-12-31',
        settled_amount_inr: '25000.00',
        settled_at: '2026-12-31T10:00:00Z',
      }),
    );
    await settleWithTransaction(TOKEN, 'occ-1', 'txn-9');
    expect(call(fetchMock)).toMatchObject({
      url: `${BASE}/occurrences/occ-1/settle-with-transaction`,
      method: 'POST',
      body: { transaction_id: 'txn-9' },
    });

    fetchMock = mockFetch(
      200,
      occurrence({
        status: 'SETTLED_MANUAL_NO_TXN',
        settled_date: '2026-12-31',
        settled_amount_inr: '25000.00',
        settlement_timezone: 'Asia/Kolkata',
        settled_at: '2026-12-31T10:00:00Z',
      }),
    );
    const manual = await settleManually(TOKEN, 'occ-1', {
      settled_date: '2026-12-31',
      settled_amount_inr: '25000.00',
    });
    expect(manual.settlement_timezone).toBe('Asia/Kolkata');
    expect(call(fetchMock).body).toEqual({
      settled_date: '2026-12-31',
      settled_amount_inr: '25000.00',
    });

    fetchMock = mockFetch(200, occurrence({ status: 'SKIPPED' }));
    await skipOccurrence(TOKEN, 'occ-1');
    expect(call(fetchMock)).toMatchObject({
      url: `${BASE}/occurrences/occ-1/skip`,
      method: 'POST',
      body: undefined,
    });
    fetchMock = mockFetch(200, occurrence({ status: 'SKIPPED', settlement_note: 'holiday' }));
    await skipOccurrence(TOKEN, 'occ-1', 'holiday');
    expect(call(fetchMock).body).toEqual({ settlement_note: 'holiday' });
  });

  it('surfaces settlement errors with friendly text', async () => {
    mockFetch(422, envelope(SETTLEMENT_DATE_IN_FUTURE, 'future', 'req-9'));
    const failure: unknown = await settleManually(TOKEN, 'occ-1', {
      settled_date: '2027-01-01',
      settled_amount_inr: '1.00',
    }).catch((caught: unknown) => caught);
    expect(failure).toBeInstanceOf(ApiError);
    expect(describeApiError(failure)).toEqual({
      message: 'The settlement date cannot be later than today.',
      code: SETTLEMENT_DATE_IN_FUTURE,
      requestId: 'req-9',
    });
  });
});
