import type { ReactNode } from 'react';

export const inputClass =
  'mt-1 w-full rounded-lg border border-field bg-inset px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-emerald-500 focus:outline-none focus:ring-1 focus:ring-emerald-500';
export const primaryButton =
  'rounded-lg bg-emerald-500 px-4 py-2 text-sm font-semibold text-on-accent hover:bg-accent-hover disabled:opacity-60';
export const secondaryButton =
  'rounded-lg border border-line px-3 py-1 text-sm text-slate-700 hover:bg-hover disabled:opacity-60';

/** Label wraps the control (so getByLabelText works); hint/error sit outside the label. */
export function Field({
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
