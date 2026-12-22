import { useState } from 'react';

import { useAuth } from '../auth/authContext.ts';

type Mode = 'signIn' | 'signUp';

const inputClass =
  'mt-1 w-full rounded-md border border-slate-300 px-3 py-2 text-sm shadow-sm focus:border-emerald-500 focus:outline-none focus:ring-1 focus:ring-emerald-500';

export function AuthPanel() {
  const { signIn, signUp } = useAuth();
  const [mode, setMode] = useState<Mode>('signIn');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const isSignUp = mode === 'signUp';

  function switchMode(next: Mode) {
    setMode(next);
    setError(null);
    setNotice(null);
  }

  async function handleSubmit() {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      if (isSignUp) {
        const result = await signUp(email.trim(), password);
        if (result.needsConfirmation) {
          setNotice('Check your inbox to confirm your email address, then sign in.');
          setMode('signIn');
        }
      } else {
        await signIn(email.trim(), password);
      }
      setPassword('');
    } catch (cause: unknown) {
      setError(cause instanceof Error ? cause.message : 'Authentication failed.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      <h2 id="account-heading" className="text-lg font-semibold">
        {isSignUp ? 'Create your account' : 'Sign in'}
      </h2>
      <form
        className="mt-4 space-y-4"
        aria-labelledby="account-heading"
        onSubmit={(event) => {
          event.preventDefault();
          void handleSubmit();
        }}
      >
        <label className="block text-sm font-medium text-slate-700">
          Email
          <input
            className={inputClass}
            type="email"
            name="email"
            autoComplete="email"
            required
            value={email}
            onChange={(event) => {
              setEmail(event.target.value);
            }}
          />
        </label>
        <label className="block text-sm font-medium text-slate-700">
          Password
          <input
            className={inputClass}
            type="password"
            name="password"
            autoComplete={isSignUp ? 'new-password' : 'current-password'}
            minLength={isSignUp ? 8 : undefined}
            required
            value={password}
            onChange={(event) => {
              setPassword(event.target.value);
            }}
          />
        </label>
        {error ? (
          <p role="alert" className="text-sm text-rose-400">
            {error}
          </p>
        ) : null}
        {notice ? <p className="text-sm text-emerald-400">{notice}</p> : null}
        <button
          type="submit"
          disabled={busy}
          className="w-full rounded-lg bg-emerald-500 px-4 py-2 text-sm font-semibold text-on-accent transition-colors duration-150 hover:bg-accent-hover disabled:opacity-60"
        >
          {busy ? 'Please wait…' : isSignUp ? 'Create account' : 'Sign in'}
        </button>
      </form>
      <p className="mt-4 text-sm text-slate-600">
        {isSignUp ? 'Already have an account?' : 'New here?'}{' '}
        <button
          type="button"
          className="font-medium text-emerald-400 underline"
          onClick={() => {
            switchMode(isSignUp ? 'signIn' : 'signUp');
          }}
        >
          {isSignUp ? 'Sign in' : 'Create an account'}
        </button>
      </p>
    </div>
  );
}
