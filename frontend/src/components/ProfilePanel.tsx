import { useEffect, useState, type ReactNode } from 'react';

import { useAuth } from '../auth/authContext.ts';
import {
  ApiError,
  fetchProfile,
  isAccountDeletionInProgress,
  isUnauthorized,
  updateProfile,
  type Profile,
} from '../lib/apiClient.ts';
import { SkeletonCard } from './ui.tsx';
import { formatINR } from '../lib/formatters.ts';
import {
  buildProfileUpdate,
  listTimezones,
  toFormValues,
  type ProfileFormValues,
} from '../lib/profileForm.ts';

type LoadState =
  | { kind: 'loading' }
  | { kind: 'ready'; profile: Profile }
  | { kind: 'locked' }
  | { kind: 'expired' }
  | { kind: 'error'; message: string; code: string; requestId: string | null };

type FieldErrors = Partial<Record<keyof ProfileFormValues, string>>;

const inputClass =
  'mt-1 w-full rounded-md border border-slate-300 px-3 py-2 text-sm shadow-sm focus:border-emerald-500 focus:outline-none focus:ring-1 focus:ring-emerald-500';

const TIMEZONES = listTimezones();

function describeError(error: unknown): Extract<LoadState, { kind: 'error' }> {
  if (error instanceof ApiError) {
    return { kind: 'error', message: error.message, code: error.code, requestId: error.requestId };
  }
  return { kind: 'error', message: 'Unexpected error.', code: 'UNKNOWN', requestId: null };
}

function classify(error: unknown): LoadState {
  if (isAccountDeletionInProgress(error)) {
    return { kind: 'locked' };
  }
  if (isUnauthorized(error)) {
    return { kind: 'expired' };
  }
  return describeError(error);
}

function Field({
  label,
  error,
  hint,
  children,
}: {
  label: string;
  error?: string | undefined;
  hint?: string;
  children: ReactNode;
}) {
  const message = error ?? hint;
  return (
    <div>
      <label className="block text-sm font-medium text-slate-700">
        {label}
        {children}
      </label>
      {message ? (
        <p className={`mt-1 text-xs ${error ? 'text-rose-400' : 'text-slate-500'}`}>{message}</p>
      ) : null}
    </div>
  );
}

export function ProfilePanel({ accessToken }: { accessToken: string }) {
  const { signOut } = useAuth();
  const [state, setState] = useState<LoadState>({ kind: 'loading' });
  const [values, setValues] = useState<ProfileFormValues | null>(null);
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({});
  const [saving, setSaving] = useState(false);
  const [saveMessage, setSaveMessage] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    fetchProfile(accessToken, controller.signal)
      .then((profile) => {
        setState({ kind: 'ready', profile });
        setValues(toFormValues(profile));
      })
      .catch((error: unknown) => {
        if (!controller.signal.aborted) {
          setState(classify(error));
        }
      });
    return () => {
      controller.abort();
    };
  }, [accessToken]);

  if (state.kind === 'loading') {
    return <SkeletonCard label="Loading your profile…" lines={3} />;
  }

  if (state.kind === 'locked') {
    return (
      <div role="alert" className="rounded-md border border-amber-500/30 bg-amber-500/10 p-4 text-amber-200">
        <p className="font-medium">Account deletion in progress</p>
        <p className="mt-1 text-sm">
          This account has been scheduled for deletion and can no longer be used.
        </p>
        <p className="mt-1 font-mono text-xs">ACCOUNT_DELETION_IN_PROGRESS</p>
      </div>
    );
  }

  if (state.kind === 'expired') {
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

  if (state.kind === 'error') {
    return (
      <div role="alert" className="text-rose-400">
        <p>Could not load your profile: {state.message}</p>
        <p className="font-mono text-xs">
          {state.code}
          {state.requestId ? ` · request ${state.requestId}` : ''}
        </p>
      </div>
    );
  }

  const profile = state.profile;
  const form = values ?? toFormValues(profile);

  function update<K extends keyof ProfileFormValues>(key: K, value: ProfileFormValues[K]) {
    setValues({ ...form, [key]: value });
    setSaveMessage(null);
  }

  async function handleSubmit() {
    setSaveError(null);
    setSaveMessage(null);
    const result = buildProfileUpdate(profile, form);
    if (!result.ok) {
      setFieldErrors(result.errors);
      return;
    }
    setFieldErrors({});
    if (Object.keys(result.changes).length === 0) {
      setSaveMessage('No changes to save.');
      return;
    }
    setSaving(true);
    try {
      const saved = await updateProfile(accessToken, result.changes);
      setState({ kind: 'ready', profile: saved });
      setValues(toFormValues(saved));
      setSaveMessage('Profile saved.');
    } catch (error: unknown) {
      const next = classify(error);
      if (next.kind === 'error') {
        setSaveError(`${next.message} (${next.code})`);
      } else {
        setState(next);
      }
    } finally {
      setSaving(false);
    }
  }

  return (
    <div>
      <h2 id="profile-heading" className="text-lg font-semibold">
        Profile &amp; Defaults
      </h2>
      <p className="mt-1 text-sm text-slate-600">
        Safety buffer {formatINR(Number(profile.safety_buffer_inr))} · {profile.default_horizon_days}
        -day horizon · {profile.timezone}
      </p>
      <form
        aria-labelledby="profile-heading"
        className="mt-4 grid gap-4 sm:grid-cols-2"
        noValidate
        onSubmit={(event) => {
          event.preventDefault();
          void handleSubmit();
        }}
      >
        <Field label="Display name" error={fieldErrors.displayName}>
          <input
            className={inputClass}
            name="display_name"
            maxLength={120}
            value={form.displayName}
            onChange={(event) => {
              update('displayName', event.target.value);
            }}
          />
        </Field>
        <Field
          label="Safety buffer (₹ INR)"
          error={fieldErrors.safetyBufferInr}
          hint="Money you never want to plan below, e.g. 5000.00"
        >
          <input
            className={inputClass}
            name="safety_buffer_inr"
            inputMode="decimal"
            value={form.safetyBufferInr}
            onChange={(event) => {
              update('safetyBufferInr', event.target.value);
            }}
          />
        </Field>
        <Field
          label="Default horizon (days)"
          error={fieldErrors.defaultHorizonDays}
          hint="1 to 365"
        >
          <input
            className={inputClass}
            name="default_horizon_days"
            type="number"
            min={1}
            max={365}
            step={1}
            value={form.defaultHorizonDays}
            onChange={(event) => {
              update('defaultHorizonDays', event.target.value);
            }}
          />
        </Field>
        <Field label="Timezone" error={fieldErrors.timezone}>
          <input
            className={inputClass}
            name="timezone"
            list="timezone-options"
            value={form.timezone}
            onChange={(event) => {
              update('timezone', event.target.value);
            }}
          />
          <datalist id="timezone-options">
            {TIMEZONES.map((zone) => (
              <option key={zone} value={zone} />
            ))}
          </datalist>
        </Field>
        <Field label="Income certainty">
          <select
            className={inputClass}
            name="default_income_certainty"
            value={form.defaultIncomeCertainty}
            onChange={(event) => {
              update(
                'defaultIncomeCertainty',
                event.target.value === 'INCLUDE_ESTIMATED' ? 'INCLUDE_ESTIMATED' : 'CONFIRMED_ONLY',
              );
            }}
          >
            <option value="CONFIRMED_ONLY">Confirmed income only</option>
            <option value="INCLUDE_ESTIMATED">Include estimated income</option>
          </select>
        </Field>
        <div className="flex items-end gap-3 sm:col-span-2">
          <button
            type="submit"
            disabled={saving}
            className="rounded-md bg-emerald-500 px-4 py-2 text-sm font-medium text-on-accent hover:bg-accent-hover disabled:opacity-60"
          >
            {saving ? 'Saving…' : 'Save changes'}
          </button>
          {saveMessage ? <p className="text-sm text-emerald-400">{saveMessage}</p> : null}
          {saveError ? (
            <p role="alert" className="text-sm text-rose-400">
              Could not save: {saveError}
            </p>
          ) : null}
        </div>
      </form>
    </div>
  );
}
