import { vi } from 'vitest';

import type { AuthGateway, AuthSession, SignUpResult } from '../auth/gateway.ts';

export const TEST_SESSION: AuthSession = {
  accessToken: 'test-access-token-abc',
  userId: '6f1c2b8e-1d3a-4c5e-9f00-0123456789ab',
  email: 'asha@example.test',
};

export function fakeAuthGateway(initial: AuthSession | null = null) {
  let listener: ((session: AuthSession | null) => void) | null = null;
  const gateway = {
    getSession: vi.fn(() => Promise.resolve(initial)),
    onSessionChange: vi.fn((next: (session: AuthSession | null) => void) => {
      listener = next;
      return () => {
        listener = null;
      };
    }),
    signIn: vi.fn<(email: string, password: string) => Promise<void>>(() => Promise.resolve()),
    signUp: vi.fn<(email: string, password: string) => Promise<SignUpResult>>(() =>
      Promise.resolve({ needsConfirmation: true }),
    ),
    signOut: vi.fn(() => Promise.resolve()),
  } satisfies AuthGateway;
  return {
    gateway,
    emit(session: AuthSession | null) {
      listener?.(session);
    },
  };
}
