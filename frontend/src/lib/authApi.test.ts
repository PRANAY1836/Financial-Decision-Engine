import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  ACCOUNT_DELETION_IN_PROGRESS,
  ApiError,
  fetchHealth,
  fetchProfile,
  isAccountDeletionInProgress,
  isUnauthorized,
  updateProfile,
  type Profile,
} from './apiClient.ts';

const PROFILE: Profile = {
  user_id: '6f1c2b8e-1d3a-4c5e-9f00-0123456789ab',
  display_name: null,
  timezone: 'Asia/Kolkata',
  currency_code: 'INR',
  safety_buffer_inr: '0.00',
  default_horizon_days: 30,
  default_income_certainty: 'CONFIRMED_ONLY',
  created_at: '2026-12-13T10:00:00Z',
  updated_at: '2026-12-13T10:00:00Z',
};

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

function envelope(code: string, message: string) {
  return { error: { code, message, details: null, request_id: 'req-0001' } };
}

type FetchFn = (url: string, init: RequestInit) => Promise<Response>;

describe('authenticated API client', () => {
  beforeEach(() => {
    vi.stubEnv('VITE_API_BASE_URL', 'http://localhost:8000');
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('attaches the Bearer access token to GET /api/v1/me', async () => {
    const fetchMock = vi.fn<FetchFn>(() => Promise.resolve(jsonResponse(200, PROFILE)));
    vi.stubGlobal('fetch', fetchMock);

    await expect(fetchProfile('token-123')).resolves.toEqual(PROFILE);

    const [url, init] = fetchMock.mock.calls[0] ?? [];
    expect(url).toBe('http://localhost:8000/api/v1/me');
    expect(init?.method).toBe('GET');
    expect(init?.headers).toMatchObject({ Authorization: 'Bearer token-123' });
  });

  it('sends PATCH /api/v1/me with the token and a JSON body of decimal strings', async () => {
    const saved = { ...PROFILE, safety_buffer_inr: '2500.50' };
    const fetchMock = vi.fn<FetchFn>(() => Promise.resolve(jsonResponse(200, saved)));
    vi.stubGlobal('fetch', fetchMock);

    await expect(updateProfile('token-456', { safety_buffer_inr: '2500.50' })).resolves.toEqual(
      saved,
    );

    const [, init] = fetchMock.mock.calls[0] ?? [];
    expect(init?.method).toBe('PATCH');
    expect(init?.headers).toMatchObject({
      Authorization: 'Bearer token-456',
      'Content-Type': 'application/json',
    });
    expect(init?.body).toBe('{"safety_buffer_inr":"2500.50"}');
  });

  it('never sends Authorization to the public health endpoint', async () => {
    const fetchMock = vi.fn<FetchFn>(() =>
      Promise.resolve(
        jsonResponse(200, {
          status: 'ok',
          database: 'connected',
          environment: 'local',
          request_id: null,
        }),
      ),
    );
    vi.stubGlobal('fetch', fetchMock);
    await fetchHealth();
    const [, init] = fetchMock.mock.calls[0] ?? [];
    expect(init?.headers).not.toHaveProperty('Authorization');
  });

  it('surfaces 401 UNAUTHORIZED as an ApiError', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(jsonResponse(401, envelope('UNAUTHORIZED', 'Authentication required.'))),
      ),
    );
    const error: unknown = await fetchProfile('expired').catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 401, code: 'UNAUTHORIZED', requestId: 'req-0001' });
    expect(isUnauthorized(error)).toBe(true);
    expect(isAccountDeletionInProgress(error)).toBe(false);
  });

  it('surfaces 403 ACCOUNT_DELETION_IN_PROGRESS as an ApiError', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(
          jsonResponse(403, envelope(ACCOUNT_DELETION_IN_PROGRESS, 'Account deletion is in progress.')),
        ),
      ),
    );
    const error: unknown = await updateProfile('t', { timezone: 'UTC' }).catch((e: unknown) => e);
    expect(isAccountDeletionInProgress(error)).toBe(true);
    expect(isUnauthorized(error)).toBe(false);
  });

  it('rejects a profile whose money field is not a two-decimal string', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(jsonResponse(200, { ...PROFILE, safety_buffer_inr: 12.5 }))),
    );
    await expect(fetchProfile('t')).rejects.toMatchObject({ code: 'INVALID_RESPONSE' });
  });
});
