import { createContext, useContext } from 'react';

import type { AuthSession, SignUpResult } from './gateway.ts';

export type AuthStatus = 'unconfigured' | 'loading' | 'signedOut' | 'signedIn';

export interface AuthContextValue {
  status: AuthStatus;
  session: AuthSession | null;
  signIn: (email: string, password: string) => Promise<void>;
  signUp: (email: string, password: string) => Promise<SignUpResult>;
  signOut: () => Promise<void>;
}

const notConfigured = (): Promise<never> =>
  Promise.reject(new Error('Authentication is not configured.'));

export const AuthContext = createContext<AuthContextValue>({
  status: 'unconfigured',
  session: null,
  signIn: notConfigured,
  signUp: notConfigured,
  signOut: notConfigured,
});

export function useAuth(): AuthContextValue {
  return useContext(AuthContext);
}
