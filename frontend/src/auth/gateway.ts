/**
 * Supabase Auth gateway (ADR-0007).
 *
 * Supabase is used in the browser strictly for authentication: sign-in,
 * sign-up, sign-out and session tracking. The raw Supabase client is never
 * exported, so no component can query database tables from the browser; all
 * data goes through the FastAPI backend with a Bearer access token. ESLint
 * forbids importing @supabase/supabase-js anywhere but this file.
 */
import { createClient, type Session } from '@supabase/supabase-js';

export interface AuthSession {
  accessToken: string;
  userId: string;
  email: string | null;
}

export interface SignUpResult {
  /** True when the project requires e-mail confirmation before the first sign-in. */
  needsConfirmation: boolean;
}

export interface AuthGateway {
  getSession(): Promise<AuthSession | null>;
  onSessionChange(listener: (session: AuthSession | null) => void): () => void;
  signIn(email: string, password: string): Promise<void>;
  signUp(email: string, password: string): Promise<SignUpResult>;
  signOut(): Promise<void>;
}

export class AuthFailure extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'AuthFailure';
  }
}

function toAuthSession(session: Session | null): AuthSession | null {
  if (!session) {
    return null;
  }
  return {
    accessToken: session.access_token,
    userId: session.user.id,
    email: session.user.email ?? null,
  };
}

export function readSupabaseConfig(): { url: string; anonKey: string } | null {
  const url = import.meta.env.VITE_SUPABASE_URL?.trim();
  const anonKey = import.meta.env.VITE_SUPABASE_ANON_KEY?.trim();
  if (!url || !anonKey) {
    return null;
  }
  return { url, anonKey };
}

export function createSupabaseAuthGateway(url: string, anonKey: string): AuthGateway {
  const { auth } = createClient(url, anonKey, {
    auth: { persistSession: true, autoRefreshToken: true, detectSessionInUrl: true },
  });

  return {
    async getSession() {
      const { data, error } = await auth.getSession();
      if (error) {
        return null;
      }
      return toAuthSession(data.session);
    },
    onSessionChange(listener) {
      const { data } = auth.onAuthStateChange((_event, session) => {
        listener(toAuthSession(session));
      });
      return () => {
        data.subscription.unsubscribe();
      };
    },
    async signIn(email, password) {
      const { error } = await auth.signInWithPassword({ email, password });
      if (error) {
        throw new AuthFailure(error.message);
      }
    },
    async signUp(email, password) {
      const { data, error } = await auth.signUp({ email, password });
      if (error) {
        throw new AuthFailure(error.message);
      }
      return { needsConfirmation: data.session === null };
    },
    async signOut() {
      const { error } = await auth.signOut();
      if (error) {
        throw new AuthFailure(error.message);
      }
    },
  };
}

let defaultGateway: AuthGateway | null | undefined;

/** The app-wide gateway, or null when VITE_SUPABASE_URL / VITE_SUPABASE_ANON_KEY are unset. */
export function getDefaultAuthGateway(): AuthGateway | null {
  if (defaultGateway === undefined) {
    const config = readSupabaseConfig();
    defaultGateway = config ? createSupabaseAuthGateway(config.url, config.anonKey) : null;
  }
  return defaultGateway;
}
