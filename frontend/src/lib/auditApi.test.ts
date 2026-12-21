import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  ApiError,
  commitCsvImport,
  createScenario,
  createTransaction,
  createTransfer,
  fetchAuditEvents,
  IDEMPOTENCY_KEY_HEADER,
  recordSnapshot,
  settleManually,
  settleWithTransaction,
  voidTransaction,
  voidTransfer,
  type ScenarioCreate,
  type TransactionCreate,
  type TransferCreate,
} from './apiClient.ts';
import { describeApiError } from './apiErrors.ts';
import {
  auditEvent,
  auditEventsPage,
  envelope,
  jsonResponse,
  type FetchFn,
} from '../test/fixtures.ts';

const TOKEN = 'token-xyz';
const BASE = 'http://localhost:8000/api/v1';
const UUID_V4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

function mockFetch(status: number, body: unknown) {
  const fetchMock = vi.fn<FetchFn>(() => Promise.resolve(jsonResponse(status, body)));
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

function sentHeaders(fetchMock: ReturnType<typeof mockFetch>, call = 0): Record<string, string> {
  return (fetchMock.mock.calls[call]?.[1].headers ?? {}) as Record<string, string>;
}

const TXN: TransactionCreate = {
  account_id: 'acc-1',
  txn_type: 'EXPENSE',
  amount_inr: '250.00',
  txn_date: '2026-03-14',
  merchant_or_title: 'Shop',
};
const TRANSFER: TransferCreate = {
  from_account_id: 'acc-1',
  to_account_id: 'acc-2',
  amount_inr: '10.00',
  transfer_date: '2026-03-14',
};
const SCENARIO = {
  title: 'Laptop',
  purchase_amount_inr: '60000.00',
  target_date: '2026-03-20',
} as ScenarioCreate;

/** Every high-value write, called with and without a caller-supplied key. */
const WRITES: [string, (key?: string) => Promise<unknown>][] = [
  ['createTransaction', (key) => createTransaction(TOKEN, TXN, keyed(key))],
  ['voidTransaction', (key) => voidTransaction(TOKEN, 'txn-1', undefined, keyed(key))],
  ['createTransfer', (key) => createTransfer(TOKEN, TRANSFER, keyed(key))],
  ['voidTransfer', (key) => voidTransfer(TOKEN, 'tr-1', 'oops', keyed(key))],
  [
    'recordSnapshot',
    (key) =>
      recordSnapshot(
        TOKEN,
        'acc-1',
        {
          balance_inr: '1.00',
          balance_basis: 'AVAILABLE',
          boundary_mode: 'END_OF_DAY',
          snapshot_date: '2026-03-14',
        },
        keyed(key),
      ),
  ],
  ['commitCsvImport', (key) => commitCsvImport(TOKEN, 'batch-1', [], keyed(key))],
  ['settleWithTransaction', (key) => settleWithTransaction(TOKEN, 'occ-1', 'txn-1', keyed(key))],
  [
    'settleManually',
    (key) =>
      settleManually(
        TOKEN,
        'occ-1',
        { settled_date: '2026-03-14', settled_amount_inr: '5.00' },
        keyed(key),
      ),
  ],
  ['createScenario', (key) => createScenario(TOKEN, SCENARIO, keyed(key))],
];

function keyed(key: string | undefined) {
  return key === undefined ? {} : { idempotencyKey: key };
}

describe('Idempotency-Key on high-value writes', () => {
  beforeEach(() => {
    vi.stubEnv('VITE_API_BASE_URL', 'http://localhost:8000');
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it.each(WRITES)('%s sends a fresh random UUID by default', async (_name, write) => {
    const fetchMock = mockFetch(500, envelope('INTERNAL_ERROR', 'stop here'));
    await expect(write()).rejects.toBeInstanceOf(ApiError);
    await expect(write()).rejects.toBeInstanceOf(ApiError);
    const first = sentHeaders(fetchMock, 0)[IDEMPOTENCY_KEY_HEADER];
    const second = sentHeaders(fetchMock, 1)[IDEMPOTENCY_KEY_HEADER];
    expect(first).toMatch(UUID_V4);
    expect(second).toMatch(UUID_V4);
    expect(first).not.toBe(second);
    expect(fetchMock.mock.calls[0]?.[1].method).toBe('POST');
  });

  it.each(WRITES)('%s sends the caller key unchanged for a retry', async (_name, write) => {
    const fetchMock = mockFetch(500, envelope('INTERNAL_ERROR', 'stop here'));
    await expect(write('retry-key-1')).rejects.toBeInstanceOf(ApiError);
    await expect(write('retry-key-1')).rejects.toBeInstanceOf(ApiError);
    expect(sentHeaders(fetchMock, 0)[IDEMPOTENCY_KEY_HEADER]).toBe('retry-key-1');
    expect(sentHeaders(fetchMock, 1)[IDEMPOTENCY_KEY_HEADER]).toBe('retry-key-1');
  });

  it('leaves reads and other writes without the header', async () => {
    const fetchMock = mockFetch(200, auditEventsPage());
    await fetchAuditEvents(TOKEN);
    expect(IDEMPOTENCY_KEY_HEADER in sentHeaders(fetchMock)).toBe(false);
  });

  it.each([
    ['IDEMPOTENCY_CONFLICT', 409, 'still being processed'],
    ['IDEMPOTENCY_KEY_REUSED', 422, 'does not match the original request'],
    ['IDEMPOTENCY_CLAIM_LOST', 409, 'changed nothing'],
    ['INVALID_IDEMPOTENCY_KEY', 422, 'invalid retry key'],
  ])('explains %s', async (code, status, text) => {
    mockFetch(status, envelope(code, 'server text'));
    const caught: unknown = await createTransaction(TOKEN, TXN).catch((error: unknown) => error);
    const described = describeApiError(caught);
    expect(described.code).toBe(code);
    expect(described.message).toContain(text);
  });
});

describe('fetchAuditEvents', () => {
  beforeEach(() => {
    vi.stubEnv('VITE_API_BASE_URL', 'http://localhost:8000');
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('fetches /audit-events with the bearer token and no query by default', async () => {
    const fetchMock = mockFetch(200, auditEventsPage());
    const page = await fetchAuditEvents(TOKEN);
    const [url, init] = fetchMock.mock.calls[0] ?? [];
    expect(url).toBe(`${BASE}/audit-events`);
    expect(init?.method).toBe('GET');
    expect(sentHeaders(fetchMock).Authorization).toBe(`Bearer ${TOKEN}`);
    expect(page.items.map((item) => item.event_type)).toEqual([
      'csv_import.committed',
      'transaction.voided',
      'transaction.created',
    ]);
    expect(page.total_count).toBe(3);
  });

  it('sends filters and paging as query parameters', async () => {
    const fetchMock = mockFetch(200, auditEventsPage({ items: [], total_count: 0, offset: 50 }));
    await fetchAuditEvents(TOKEN, {
      eventType: 'transfer.voided',
      entityType: 'transfer',
      limit: 50,
      offset: 50,
    });
    expect(fetchMock.mock.calls[0]?.[0]).toBe(
      `${BASE}/audit-events?event_type=transfer.voided&entity_type=transfer&limit=50&offset=50`,
    );
  });

  it.each([
    ['items not a list', { ...auditEventsPage(), items: {} }],
    ['negative total', { ...auditEventsPage(), total_count: -1 }],
    ['more items than the limit', { ...auditEventsPage(), limit: 1 }],
    ['local timestamp', auditEventsPage({ items: [auditEvent({ created_at: '2026-03-15' })] })],
    ['nested metadata', auditEventsPage({ items: [auditEvent({ metadata: { a: { b: 1 } } as never })] })],
    ['fractional count', auditEventsPage({ items: [auditEvent({ metadata: { n: 1.5 } })] })],
    ['metadata list', auditEventsPage({ items: [auditEvent({ metadata: [] as never })] })],
    ['blank event type', auditEventsPage({ items: [auditEvent({ event_type: '' })] })],
    ['missing entity id', { ...auditEventsPage(), items: [{ ...auditEvent(), entity_id: undefined }] }],
  ])('rejects a malformed response (%s)', async (_label, body) => {
    mockFetch(200, body);
    await expect(fetchAuditEvents(TOKEN)).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
  });

  it('surfaces the deletion lockout as an ApiError', async () => {
    mockFetch(403, envelope('ACCOUNT_DELETION_IN_PROGRESS', 'locked'));
    await expect(fetchAuditEvents(TOKEN)).rejects.toMatchObject({
      status: 403,
      code: 'ACCOUNT_DELETION_IN_PROGRESS',
    });
  });
});
