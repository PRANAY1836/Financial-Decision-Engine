import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  ApiError,
  DELETION_ALREADY_REQUESTED,
  fetchDeletionStatus,
  requestAccountDeletion,
} from './apiClient.ts';
import {
  deletionRequest,
  envelope,
  jsonResponse,
  sentJson,
  type FetchFn,
} from '../test/fixtures.ts';

const TOKEN = 'token-xyz';
const URL_DELETION = 'http://localhost:8000/api/v1/me/deletion';

function mockFetch(status: number, body: unknown) {
  const fetchMock = vi.fn<FetchFn>(() => Promise.resolve(jsonResponse(status, body)));
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

async function rejection(promise: Promise<unknown>): Promise<ApiError> {
  const caught: unknown = await promise.then(
    () => null,
    (error: unknown) => error,
  );
  expect(caught).toBeInstanceOf(ApiError);
  return caught as ApiError;
}

describe('account deletion API helpers', () => {
  beforeEach(() => {
    vi.stubEnv('VITE_API_BASE_URL', 'http://localhost:8000');
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('requests deletion with the exact confirmation phrase', async () => {
    const created = deletionRequest();
    const fetchMock = mockFetch(202, { deletion_request: created });
    await expect(requestAccountDeletion(TOKEN)).resolves.toEqual(created);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] ?? [];
    expect(url).toBe(URL_DELETION);
    expect(init?.method).toBe('POST');
    expect(sentJson(init)).toEqual({ confirm_phrase: 'DELETE' });
    expect(init?.headers).toMatchObject({
      Authorization: `Bearer ${TOKEN}`,
      'Content-Type': 'application/json',
    });
    // Deletion is not one of the idempotent writes: no key is sent.
    expect(init?.headers).not.toHaveProperty('Idempotency-Key');
  });

  it('reports an already active request as 409 DELETION_ALREADY_REQUESTED', async () => {
    mockFetch(409, envelope(DELETION_ALREADY_REQUESTED, 'Already requested'));
    const error = await rejection(requestAccountDeletion(TOKEN));
    expect([error.status, error.code]).toEqual([409, DELETION_ALREADY_REQUESTED]);
  });

  it('rejects a 202 without a request', async () => {
    mockFetch(202, { deletion_request: null });
    expect((await rejection(requestAccountDeletion(TOKEN))).code).toBe('INVALID_RESPONSE');
  });

  it('fetches the latest status, or null when deletion was never requested', async () => {
    const fetchMock = mockFetch(200, { deletion_request: null });
    await expect(fetchDeletionStatus(TOKEN)).resolves.toBeNull();
    const [url, init] = fetchMock.mock.calls[0] ?? [];
    expect(url).toBe(URL_DELETION);
    expect(init?.method).toBe('GET');

    const failed = deletionRequest({
      status: 'FAILED',
      failed_at: '2026-12-21T10:05:00Z',
      failure_stage: 'AUTH_DELETE',
      attempt_count: 1,
    });
    mockFetch(200, { deletion_request: failed });
    await expect(fetchDeletionStatus(TOKEN)).resolves.toEqual(failed);
  });

  it('passes the abort signal through', async () => {
    const fetchMock = mockFetch(200, { deletion_request: null });
    const controller = new AbortController();
    await fetchDeletionStatus(TOKEN, controller.signal);
    expect(fetchMock.mock.calls[0]?.[1]?.signal).toBe(controller.signal);
  });

  it.each([
    ['no wrapper', deletionRequest()],
    ['unknown status', { deletion_request: { ...deletionRequest(), status: 'DELETED' } }],
    ['non-UTC timestamp', { deletion_request: deletionRequest({ requested_at: '2026-12-21' }) }],
    ['missing field', { deletion_request: { ...deletionRequest(), attempt_count: undefined } }],
    ['negative attempts', { deletion_request: deletionRequest({ attempt_count: -1 }) }],
    [
      'unknown failure stage',
      { deletion_request: { ...deletionRequest(), failure_stage: 'NETWORK' } },
    ],
    ['empty id', { deletion_request: deletionRequest({ id: '' }) }],
  ])('rejects a status response with %s', async (_label, body) => {
    mockFetch(200, body);
    expect((await rejection(fetchDeletionStatus(TOKEN))).code).toBe('INVALID_RESPONSE');
  });

  it('surfaces the lockout and auth errors unchanged', async () => {
    mockFetch(401, envelope('UNAUTHORIZED', 'No token'));
    expect((await rejection(fetchDeletionStatus(TOKEN))).status).toBe(401);
  });
});
