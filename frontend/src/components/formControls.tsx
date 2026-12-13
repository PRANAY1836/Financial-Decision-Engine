import type { ReactNode } from 'react';

export const inputClass =
  'mt-1 w-full rounded-md border border-slate-300 px-3 py-2 text-sm shadow-sm focus:border-emerald-600 focus:outline-none focus:ring-1 focus:ring-emerald-600';
export const primaryButton =
  'rounded-md bg-emerald-700 px-4 py-2 text-sm font-medium text-white hover:bg-emerald-800 disabled:opacity-60';
export const secondaryButton =
  'rounded-md border border-slate-300 px-3 py-1 text-sm hover:bg-slate-100 disabled:opacity-60';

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
        <p className={`mt-1 text-xs ${error ? 'text-rose-700' : 'text-slate-500'}`}>{message}</p>
      ) : null}
    </div>
  );
}
