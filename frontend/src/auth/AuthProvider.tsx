import { useEffect, useMemo, useState, type ReactNode } from 'react';

import { AuthContext, type AuthContextValue, type AuthStatus } from './authContext.ts';
import type { AuthGateway, AuthSession } from './gateway.ts';

interface AuthProviderProps {
  gateway: AuthGateway | null;
  children: ReactNode;
}

export function AuthProvider({ gateway, children }: AuthProviderProps) {
  const [session, setSession] = useState<AuthSession | null>(null);
  const [ready, setReady] = useState(false);

  useEffect(() => {
    if (!gateway) {
      return;
    }
    let active = true;
    const unsubscribe = gateway.onSessionChange((next) => {
      if (active) {
        setSession(next);
        setReady(true);
      }
    });
    gateway
      .getSession()
      .then((current) => {
        if (active) {
          setSession(current);
          setReady(true);
        }
      })
      .catch(() => {
        if (active) {
          setSession(null);
          setReady(true);
        }
      });
    return () => {
      active = false;
      unsubscribe();
    };
  }, [gateway]);

  const value = useMemo<AuthContextValue>(() => {
    let status: AuthStatus;
    if (!gateway) {
      status = 'unconfigured';
    } else if (!ready) {
      status = 'loading';
    } else {
      status = session ? 'signedIn' : 'signedOut';
    }
    const unavailable = (): Promise<never> =>
      Promise.reject(new Error('Authentication is not configured.'));
    return {
      status,
      session: gateway ? session : null,
      signIn: gateway ? (email, password) => gateway.signIn(email, password) : unavailable,
      signUp: gateway ? (email, password) => gateway.signUp(email, password) : unavailable,
      signOut: gateway
        ? async () => {
            await gateway.signOut();
            setSession(null);
          }
        : unavailable,
    };
  }, [gateway, ready, session]);

  return <AuthContext value={value}>{children}</AuthContext>;
}
