import { useAuth } from '../auth/authContext.ts';
import type { SessionProblem } from '../lib/apiErrors.ts';
import { DeletionStatusCard } from './DeletionStatusCard.tsx';

export function SessionNotice({ problem }: { problem: Exclude<SessionProblem, null> }) {
  const { session, signOut } = useAuth();
  if (problem === 'locked') {
    return (
      <div className="space-y-3">
        <div
          role="alert"
          className="rounded-md border border-amber-500/30 bg-amber-500/10 p-4 text-amber-200"
        >
          <p className="font-medium">Account deletion in progress</p>
          <p className="mt-1 text-sm">
            This account has been scheduled for deletion and can no longer be used.
          </p>
          <p className="mt-1 font-mono text-xs">ACCOUNT_DELETION_IN_PROGRESS</p>
        </div>
        {session ? <DeletionStatusCard accessToken={session.accessToken} /> : null}
      </div>
    );
  }
  return (
    <div role="alert" className="text-rose-400">
      <p>Your session has expired or is no longer valid. Please sign in again.</p>
      <button
        type="button"
        className="mt-2 rounded-md border border-rose-500/30 px-3 py-1 text-sm"
        onClick={() => {
          void signOut();
        }}
      >
        Sign in again
      </button>
    </div>
  );
}

export function InlineError({ error }: { error: { message: string; code: string } | null }) {
  if (!error) {
    return null;
  }
  return (
    <p role="alert" className="text-sm text-rose-400">
      {error.message} <span className="font-mono text-xs">({error.code})</span>
    </p>
  );
}
