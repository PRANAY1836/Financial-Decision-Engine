import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  commitCsvImport,
  createAllocation,
  createSavingsGoal,
  getImportBatch,
  getTransaction,
  listAllocations,
  listImportBatches,
  listSavingsGoals,
  previewCsvImport,
  updateAllocation,
  updateSavingsGoal,
} from './apiClient.ts';
import { describeApiError } from './apiErrors.ts';
import {
  allocation,
  envelope,
  importBatch,
  importBatchSummary,
  jsonResponse,
  savingsGoal,
  sentJson,
  transaction,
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
    body: init?.body,
  };
}

describe('savings goals, allocations and CSV import API client', () => {
  beforeEach(() => {
    vi.stubEnv('VITE_API_BASE_URL', 'http://localhost:8000');
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('lists goals (optionally with archived ones) and validates the totals', async () => {
    const fetchMock = mockFetch(200, [
      savingsGoal(),
      savingsGoal({ id: 'goal-2', progress_pct: '116.67' }),
    ]);
    expect((await listSavingsGoals(TOKEN)).map((g) => g.id)).toEqual(['goal-1', 'goal-2']);
    expect(call(fetchMock)).toMatchObject({
      url: `${BASE}/savings-goals`,
      method: 'GET',
      headers: { Authorization: `Bearer ${TOKEN}` },
    });
    const archived = mockFetch(200, []);
    await listSavingsGoals(TOKEN, { includeArchived: true });
    expect(call(archived).url).toBe(`${BASE}/savings-goals?include_archived=true`);

    for (const bad of [
      { earmarked_total_inr: 25000 },
      { planned_total_inr: '-1.00' },
      { progress_pct: '25' },
      { target_amount_inr: '0' },
    ]) {
      mockFetch(200, [savingsGoal(bad as never)]);
      await expect(listSavingsGoals(TOKEN)).rejects.toMatchObject({
        code: 'INVALID_RESPONSE',
      });
    }
  });

  it('creates and updates goals with JSON bodies', async () => {
    const created = mockFetch(201, savingsGoal());
    await createSavingsGoal(TOKEN, {
      name: 'Emergency fund',
      target_amount_inr: '100000.00',
    });
    expect(call(created)).toMatchObject({
      url: `${BASE}/savings-goals`,
      method: 'POST',
    });
    expect(sentJson(created.mock.calls[0]?.[1])).toEqual({
      name: 'Emergency fund',
      target_amount_inr: '100000.00',
    });

    const updated = mockFetch(200, savingsGoal({ is_archived: true }));
    const goal = await updateSavingsGoal(TOKEN, 'goal/1', {
      is_archived: true,
    });
    expect(goal.is_archived).toBe(true);
    expect(call(updated)).toMatchObject({
      url: `${BASE}/savings-goals/goal%2F1`,
      method: 'PATCH',
    });
    expect(sentJson(updated.mock.calls[0]?.[1])).toEqual({ is_archived: true });
  });

  it('lists, creates and updates allocations', async () => {
    const listed = mockFetch(200, [allocation()]);
    expect(await listAllocations(TOKEN, 'goal-1')).toHaveLength(1);
    expect(call(listed).url).toBe(`${BASE}/savings-goals/goal-1/allocations`);

    const created = mockFetch(201, allocation());
    await createAllocation(TOKEN, 'goal-1', {
      allocation_date: '2026-12-20',
      amount_inr: '10000.00',
    });
    expect(call(created)).toMatchObject({
      url: `${BASE}/savings-goals/goal-1/allocations`,
      method: 'POST',
    });

    const updated = mockFetch(200, allocation({ status: 'COMPLETED' }));
    expect((await updateAllocation(TOKEN, 'alloc-1', { status: 'COMPLETED' })).status).toBe(
      'COMPLETED',
    );
    expect(call(updated)).toMatchObject({
      url: `${BASE}/savings-allocations/alloc-1`,
      method: 'PATCH',
    });

    mockFetch(200, [allocation({ allocation_mode: 'SWEEP' as never })]);
    await expect(listAllocations(TOKEN, 'goal-1')).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });

  it('maps the goal conflict codes to friendly text', async () => {
    mockFetch(409, envelope('GOAL_NAME_CONFLICT', 'conflict'));
    const caught: unknown = await createSavingsGoal(TOKEN, {
      name: 'x',
      target_amount_inr: '1.00',
    }).catch((error: unknown) => error);
    expect(describeApiError(caught)).toMatchObject({
      code: 'GOAL_NAME_CONFLICT',
      message: 'You already have an active savings goal with this name.',
    });
  });

  it('uploads the raw file as text/csv with the account and filename as query parameters', async () => {
    const fetchMock = mockFetch(201, importBatch());
    const file = new File(['Date,Title,Amount\n'], 'dec statement.csv', {
      type: 'text/csv',
    });
    const batch = await previewCsvImport(TOKEN, 'acc-1', file, file.name);
    expect(batch.rows).toHaveLength(4);
    const sent = call(fetchMock);
    expect(sent).toMatchObject({
      url: `${BASE}/imports/csv/preview?account_id=acc-1&filename=dec+statement.csv`,
      method: 'POST',
      headers: { Authorization: `Bearer ${TOKEN}`, 'Content-Type': 'text/csv' },
    });
    expect(sent.body).toBe(file);
  });

  it('lists, reads and commits imports', async () => {
    const summary = importBatchSummary();
    const listed = mockFetch(200, [summary]);
    expect(await listImportBatches(TOKEN)).toHaveLength(1);
    expect(call(listed).url).toBe(`${BASE}/imports/csv`);

    const read = mockFetch(200, importBatch());
    await getImportBatch(TOKEN, 'batch-1');
    expect(call(read).url).toBe(`${BASE}/imports/csv/batch-1`);

    const committed = mockFetch(200, importBatch({ status: 'COMMITTED', imported_rows: 1 }));
    await commitCsvImport(TOKEN, 'batch-1', ['row-2']);
    expect(call(committed)).toMatchObject({
      url: `${BASE}/imports/csv/batch-1/commit`,
      method: 'POST',
    });
    expect(sentJson(committed.mock.calls[0]?.[1])).toEqual({
      skip_row_ids: ['row-2'],
    });

    mockFetch(200, importBatch({ rows: [{ status: 'NEW' } as never] }));
    await expect(getImportBatch(TOKEN, 'batch-1')).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
    mockFetch(200, summary);
    await expect(getImportBatch(TOKEN, 'batch-1')).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });

  it('maps the CSV error codes to friendly text', async () => {
    for (const [status, code, text] of [
      [413, 'CSV_FILE_TOO_LARGE', 'larger than 2 MB'],
      [422, 'CSV_TOO_MANY_ROWS', 'more than 2,000 rows'],
      [422, 'CSV_HEADER_NOT_RECOGNIZED', 'header row needs a date column'],
      [409, 'IMPORT_BATCH_ALREADY_COMMITTED', 'already committed'],
      [422, 'NO_IMPORTABLE_ROWS', 'no valid rows left'],
    ] as const) {
      mockFetch(status, envelope(code, 'raw'));
      const caught: unknown = await commitCsvImport(TOKEN, 'batch-1').catch((e: unknown) => e);
      expect(describeApiError(caught).code).toBe(code);
      expect(describeApiError(caught).message).toContain(text);
    }
  });

  it('accepts the import_batch_id on transactions', async () => {
    mockFetch(200, transaction({ import_batch_id: 'batch-1' }));
    expect((await getTransaction(TOKEN, 'txn-1')).import_batch_id).toBe('batch-1');
    mockFetch(200, transaction({ import_batch_id: 7 as never }));
    await expect(getTransaction(TOKEN, 'txn-1')).rejects.toMatchObject({
      code: 'INVALID_RESPONSE',
    });
  });
});
