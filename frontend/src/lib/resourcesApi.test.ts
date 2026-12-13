import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  ApiError,
  SNAPSHOT_BOUNDARY_IN_FUTURE,
  createAccount,
  createCategory,
  getAccount,
  listAccounts,
  listCategories,
  listSnapshots,
  recordSnapshot,
  updateAccount,
  updateCategory,
} from './apiClient.ts';
import {
  account,
  category,
  envelope,
  jsonResponse,
  snapshot,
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
    body: typeof init?.body === 'string' ? (JSON.parse(init.body) as unknown) : undefined,
  };
}

describe('accounts, snapshots and categories API client', () => {
  beforeEach(() => {
    vi.stubEnv('VITE_API_BASE_URL', 'http://localhost:8000');
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('lists accounts with the Bearer token and optional include_archived', async () => {
    const fetchMock = mockFetch(200, [account(), account({ id: 'acc-2', latest_snapshot: null, freshness_status: 'MISSING', snapshot_age_days: null })]);
    const accounts = await listAccounts(TOKEN);
    expect(accounts).toHaveLength(2);
    expect(accounts[1]?.freshness_status).toBe('MISSING');
    expect(call(fetchMock)).toMatchObject({
      url: `${BASE}/accounts`,
      method: 'GET',
      headers: { Authorization: `Bearer ${TOKEN}` },
    });

    await listAccounts(TOKEN, { includeArchived: true });
    expect(call(fetchMock, 1).url).toBe(`${BASE}/accounts?include_archived=true`);
  });

  it('creates, reads and updates an account', async () => {
    const fetchMock = mockFetch(201, account());
    await createAccount(TOKEN, { name: 'HDFC Savings', account_type: 'BANK_SAVINGS' });
    expect(call(fetchMock)).toMatchObject({
      url: `${BASE}/accounts`,
      method: 'POST',
      body: { name: 'HDFC Savings', account_type: 'BANK_SAVINGS' },
    });

    await getAccount(TOKEN, 'acc-1');
    expect(call(fetchMock, 1)).toMatchObject({ url: `${BASE}/accounts/acc-1`, method: 'GET' });

    await updateAccount(TOKEN, 'acc/1', { is_archived: true });
    expect(call(fetchMock, 2)).toMatchObject({
      url: `${BASE}/accounts/acc%2F1`,
      method: 'PATCH',
      body: { is_archived: true },
    });
  });

  it('records a snapshot with money as a decimal string', async () => {
    const fetchMock = mockFetch(201, snapshot());
    const saved = await recordSnapshot(TOKEN, 'acc-1', {
      balance_inr: '12500.50',
      balance_basis: 'LEDGER',
      boundary_mode: 'AS_OF_TIMESTAMP',
      snapshot_date: '2026-12-12',
      snapshot_time_at: '2026-12-12T06:30:00.000Z',
      snapshot_timezone: 'Asia/Kolkata',
    });
    expect(saved.balance_inr).toBe('125000.50');
    const sent = call(fetchMock);
    expect(sent).toMatchObject({ url: `${BASE}/accounts/acc-1/snapshots`, method: 'POST' });
    expect(sent.body).toEqual({
      balance_inr: '12500.50',
      balance_basis: 'LEDGER',
      boundary_mode: 'AS_OF_TIMESTAMP',
      snapshot_date: '2026-12-12',
      snapshot_time_at: '2026-12-12T06:30:00.000Z',
      snapshot_timezone: 'Asia/Kolkata',
    });
  });

  it('surfaces SNAPSHOT_BOUNDARY_IN_FUTURE as an ApiError with its code', async () => {
    mockFetch(422, envelope(SNAPSHOT_BOUNDARY_IN_FUTURE, 'The snapshot boundary is in the future.'));
    const error = await recordSnapshot(TOKEN, 'acc-1', {
      balance_inr: '1.00',
      balance_basis: 'AVAILABLE',
      boundary_mode: 'END_OF_DAY',
      snapshot_date: '2999-01-01',
    }).catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 422, code: SNAPSHOT_BOUNDARY_IN_FUTURE, requestId: 'req-0001' });
  });

  it('lists snapshots with an optional limit', async () => {
    const fetchMock = mockFetch(200, [snapshot(), snapshot({ id: 'snap-2', cutoff_rank: 1, boundary_mode: 'START_OF_DAY' })]);
    const snapshots = await listSnapshots(TOKEN, 'acc-1', { limit: 50 });
    expect(snapshots.map((s) => s.id)).toEqual(['snap-1', 'snap-2']);
    expect(call(fetchMock).url).toBe(`${BASE}/accounts/acc-1/snapshots?limit=50`);
  });

  it('lists, creates and updates categories', async () => {
    const fetchMock = mockFetch(200, [category(), category({ id: 'cat-2', name: 'Salary', kind: 'INCOME' })]);
    expect(await listCategories(TOKEN, { kind: 'INCOME', includeArchived: true })).toHaveLength(2);
    expect(call(fetchMock).url).toBe(`${BASE}/categories?kind=INCOME&include_archived=true`);

    fetchMock.mockImplementation(() => Promise.resolve(jsonResponse(201, category({ is_system: false }))));
    await createCategory(TOKEN, { name: 'Pets', kind: 'EXPENSE' });
    expect(call(fetchMock, 1)).toMatchObject({ method: 'POST', body: { name: 'Pets', kind: 'EXPENSE' } });

    await updateCategory(TOKEN, 'cat-1', { is_archived: true });
    expect(call(fetchMock, 2)).toMatchObject({
      url: `${BASE}/categories/cat-1`,
      method: 'PATCH',
      body: { is_archived: true },
    });
  });

  it.each([
    ['float balance', [account({ latest_snapshot: { ...snapshot(), balance_inr: 125000.5 as unknown as string } })]],
    ['unknown freshness', [account({ freshness_status: 'OLD' as unknown as 'FRESH' })]],
    ['not a list', { accounts: [] }],
  ])('rejects an unexpected accounts shape (%s)', async (_label, body) => {
    mockFetch(200, body);
    await expect(listAccounts(TOKEN)).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
  });
});
