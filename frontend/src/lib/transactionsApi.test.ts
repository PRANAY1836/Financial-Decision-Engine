import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  ApiError,
  createTransaction,
  createTransfer,
  getTransaction,
  listSnapshotDecisions,
  listTransactions,
  listTransfers,
  recordSnapshotDecision,
  TRANSFER_INTEGRITY_VIOLATION,
  updateTransaction,
  voidTransaction,
  voidTransfer,
} from './apiClient.ts';
import { describeApiError } from './apiErrors.ts';
import {
  decision,
  envelope,
  jsonResponse,
  sentJson,
  transaction,
  transfer,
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

describe('transactions, transfers and decisions API client', () => {
  beforeEach(() => {
    vi.stubEnv('VITE_API_BASE_URL', 'http://localhost:8000');
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('lists transactions with every filter as query parameters', async () => {
    const fetchMock = mockFetch(200, [transaction(), transaction({ id: 'txn-2', direction: 'CREDIT', txn_type: 'INCOME' })]);
    const listed = await listTransactions(TOKEN, {
      accountId: 'acc 1',
      categoryId: 'cat-1',
      txnType: 'EXPENSE',
      status: 'POSTED',
      fromDate: '2026-12-01',
      toDate: '2026-12-31',
      includeVoided: true,
      limit: 20,
      offset: 40,
    });
    expect(listed).toHaveLength(2);
    expect(call(fetchMock)).toMatchObject({
      url:
        `${BASE}/transactions?account_id=acc+1&category_id=cat-1&txn_type=EXPENSE&status=POSTED` +
        '&from_date=2026-12-01&to_date=2026-12-31&include_voided=true&limit=20&offset=40',
      method: 'GET',
      headers: { Authorization: `Bearer ${TOKEN}` },
    });
  });

  it('omits unset filters and include_voided=false', async () => {
    const fetchMock = mockFetch(200, []);
    await listTransactions(TOKEN, { includeVoided: false });
    expect(call(fetchMock).url).toBe(`${BASE}/transactions`);
  });

  it('rejects responses whose amounts are not positive two-decimal strings', async () => {
    mockFetch(200, [{ ...transaction(), amount_inr: 1250.5 }]);
    await expect(listTransactions(TOKEN)).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
    mockFetch(200, transaction({ amount_inr: '-5.00' }));
    await expect(getTransaction(TOKEN, 'txn-1')).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
  });

  it('creates, updates and voids a transaction', async () => {
    let fetchMock = mockFetch(201, transaction());
    await createTransaction(TOKEN, {
      account_id: 'acc-1',
      txn_type: 'EXPENSE',
      amount_inr: '1250.50',
      txn_date: '2026-12-10',
      merchant_or_title: 'Big Basket',
      category_id: 'cat-1',
    });
    expect(call(fetchMock)).toMatchObject({
      url: `${BASE}/transactions`,
      method: 'POST',
      body: {
        account_id: 'acc-1',
        txn_type: 'EXPENSE',
        amount_inr: '1250.50',
        txn_date: '2026-12-10',
        merchant_or_title: 'Big Basket',
        category_id: 'cat-1',
      },
    });

    fetchMock = mockFetch(200, transaction({ note: null }));
    await updateTransaction(TOKEN, 'txn/1', { note: null, category_id: null });
    expect(call(fetchMock)).toMatchObject({
      url: `${BASE}/transactions/txn%2F1`,
      method: 'PATCH',
      body: { note: null, category_id: null },
    });

    fetchMock = mockFetch(200, transaction({ status: 'VOIDED', voided_at: '2026-12-12T00:00:00Z' }));
    const voided = await voidTransaction(TOKEN, 'txn-1', 'duplicate');
    expect(voided.status).toBe('VOIDED');
    expect(call(fetchMock)).toMatchObject({
      url: `${BASE}/transactions/txn-1/void`,
      method: 'POST',
      body: { void_reason: 'duplicate' },
    });

    fetchMock = mockFetch(200, transaction({ status: 'VOIDED', voided_at: '2026-12-12T00:00:00Z' }));
    await voidTransaction(TOKEN, 'txn-1');
    expect(call(fetchMock).body).toBeUndefined();
  });

  it('creates, lists and voids transfers', async () => {
    let fetchMock = mockFetch(201, transfer());
    const created = await createTransfer(TOKEN, {
      from_account_id: 'acc-1',
      to_account_id: 'acc-2',
      amount_inr: '5000.00',
      transfer_date: '2026-12-11',
    });
    expect(created.out_transaction_id).toBe('leg-out');
    expect(call(fetchMock)).toMatchObject({ url: `${BASE}/transfers`, method: 'POST' });

    fetchMock = mockFetch(200, [transfer()]);
    await listTransfers(TOKEN, { includeVoided: true, limit: 10 });
    expect(call(fetchMock).url).toBe(`${BASE}/transfers?include_voided=true&limit=10`);

    fetchMock = mockFetch(200, transfer({ status: 'VOIDED', voided_at: '2026-12-12T00:00:00Z' }));
    await voidTransfer(TOKEN, 'trf-1', 'wrong account');
    expect(call(fetchMock)).toMatchObject({
      url: `${BASE}/transfers/trf-1/void`,
      method: 'POST',
      body: { void_reason: 'wrong account' },
    });
  });

  it('surfaces a transfer integrity failure as an ApiError with a friendly message', async () => {
    mockFetch(500, envelope(TRANSFER_INTEGRITY_VIOLATION, 'The transfer could not be saved.'));
    const failure = createTransfer(TOKEN, {
      from_account_id: 'acc-1',
      to_account_id: 'acc-2',
      amount_inr: '1.00',
      transfer_date: '2026-12-11',
    });
    await expect(failure).rejects.toBeInstanceOf(ApiError);
    const caught = await failure.catch((error: unknown) => error);
    expect(describeApiError(caught).message).toMatch(/nothing was changed/);
  });

  it('records and lists snapshot decisions', async () => {
    let fetchMock = mockFetch(200, decision({ decision: 'EXCLUDED_FROM_SNAPSHOT' }));
    await recordSnapshotDecision(
      TOKEN,
      { accountId: 'acc-1', snapshotId: 'snap-1', transactionId: 'txn-1' },
      { decision: 'EXCLUDED_FROM_SNAPSHOT', reason: 'after cutoff' },
    );
    expect(call(fetchMock)).toMatchObject({
      url: `${BASE}/accounts/acc-1/snapshots/snap-1/decisions/txn-1`,
      method: 'PUT',
      body: { decision: 'EXCLUDED_FROM_SNAPSHOT', reason: 'after cutoff' },
    });

    fetchMock = mockFetch(200, [decision()]);
    const listed = await listSnapshotDecisions(TOKEN, 'acc-1', 'snap-1');
    expect(listed[0]?.decision).toBe('INCLUDED_IN_SNAPSHOT');
    expect(call(fetchMock).url).toBe(`${BASE}/accounts/acc-1/snapshots/snap-1/decisions`);

    mockFetch(200, [{ ...decision(), decision: 'MAYBE' }]);
    await expect(listSnapshotDecisions(TOKEN, 'acc-1', 'snap-1')).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });
});
