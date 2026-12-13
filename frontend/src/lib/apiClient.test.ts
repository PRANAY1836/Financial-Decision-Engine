import { describe, expect, it, vi } from 'vitest';

import { ApiError, fetchHealth, getApiBaseUrl } from './apiClient.ts';

describe('apiClient', () => {
  it('uses VITE_API_BASE_URL without a trailing slash', () => {
    vi.stubEnv('VITE_API_BASE_URL', 'https://api.example.com/');
    expect(getApiBaseUrl()).toBe('https://api.example.com');
  });

  it('falls back to localhost when VITE_API_BASE_URL is empty', () => {
    vi.stubEnv('VITE_API_BASE_URL', '');
    expect(getApiBaseUrl()).toBe('http://localhost:8000');
  });

  it('turns a non-envelope error into ApiError with the X-Request-ID header', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(
          new Response('<html>bad gateway</html>', {
            status: 502,
            headers: { 'X-Request-ID': 'proxy-req-0001' },
          }),
        ),
      ),
    );
    const error: unknown = await fetchHealth().catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 502, code: 'HTTP_ERROR', requestId: 'proxy-req-0001' });
  });
});
