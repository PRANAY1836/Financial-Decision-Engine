import { useCallback, useEffect, useState } from 'react';

import {
  createCategory,
  listCategories,
  updateCategory,
  type Category,
  type CategoryKind,
} from '../lib/apiClient.ts';
import {
  describeApiError,
  sessionProblem,
  type DescribedError,
  type SessionProblem,
} from '../lib/apiErrors.ts';
import { Field, inputClass, primaryButton, secondaryButton } from './formControls.tsx';
import { SkeletonCard } from './ui.tsx';
import { InlineError, SessionNotice } from './SessionNotice.tsx';

const GROUPS: { kind: CategoryKind; title: string }[] = [
  { kind: 'EXPENSE', title: 'Expense' },
  { kind: 'INCOME', title: 'Income' },
];

type LoadState =
  | { kind: 'loading' }
  | { kind: 'ready'; categories: Category[] }
  | { kind: 'error'; error: DescribedError };

function CategoryGroup({
  title,
  categories,
  busyId,
  onToggleArchived,
}: {
  title: string;
  categories: Category[];
  busyId: string | null;
  onToggleArchived: (category: Category) => void;
}) {
  const active = categories.filter((c) => !c.is_archived);
  const archived = categories.filter((c) => c.is_archived);
  const headingId = `categories-${title.toLowerCase()}`;
  const row = (category: Category) => (
    <li
      key={category.id}
      className={`flex items-center justify-between gap-3 py-2 ${category.is_archived ? 'text-slate-400' : ''}`}
    >
      <span>
        {category.name}
        {category.is_system ? (
          <span className="ml-2 rounded bg-slate-100 px-1.5 py-0.5 text-xs text-slate-500">
            starter
          </span>
        ) : null}
      </span>
      <button
        type="button"
        className={secondaryButton}
        disabled={busyId === category.id}
        aria-label={`${category.is_archived ? 'Unarchive' : 'Archive'} ${category.name}`}
        onClick={() => {
          onToggleArchived(category);
        }}
      >
        {category.is_archived ? 'Unarchive' : 'Archive'}
      </button>
    </li>
  );
  return (
    <section aria-labelledby={headingId} className="rounded-xl border border-line bg-card shadow-xs p-4">
      <h3 id={headingId} className="font-medium">
        {title}
      </h3>
      {active.length === 0 ? <p className="mt-2 text-sm text-slate-500">No active categories.</p> : null}
      <ul className="mt-2 divide-y divide-slate-100 text-sm">{active.map(row)}</ul>
      {archived.length > 0 ? (
        <>
          <h4 className="mt-4 text-xs font-medium tracking-wide text-slate-500 uppercase">Archived</h4>
          <ul aria-label={`Archived ${title.toLowerCase()} categories`} className="mt-1 divide-y divide-slate-100 text-sm">
            {archived.map(row)}
          </ul>
        </>
      ) : null}
    </section>
  );
}

export function CategoriesPanel({ accessToken }: { accessToken: string }) {
  const [state, setState] = useState<LoadState>({ kind: 'loading' });
  const [problem, setProblem] = useState<SessionProblem>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [name, setName] = useState('');
  const [kind, setKind] = useState<CategoryKind>('EXPENSE');
  const [nameError, setNameError] = useState<string | undefined>(undefined);
  const [error, setError] = useState<DescribedError | null>(null);
  const [saving, setSaving] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);

  const handleSessionProblem = useCallback((caught: unknown): boolean => {
    const found = sessionProblem(caught);
    if (found) {
      setProblem(found);
      return true;
    }
    return false;
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    listCategories(accessToken, { includeArchived: true, signal: controller.signal })
      .then((categories) => {
        setState({ kind: 'ready', categories });
      })
      .catch((caught: unknown) => {
        if (!controller.signal.aborted && !handleSessionProblem(caught)) {
          setState({ kind: 'error', error: describeApiError(caught) });
        }
      });
    return () => {
      controller.abort();
    };
  }, [accessToken, reloadKey, handleSessionProblem]);

  async function handleCreate() {
    const trimmed = name.trim();
    if (!trimmed || trimmed.length > 80) {
      setNameError('Enter a name of 1 to 80 characters.');
      return;
    }
    setNameError(undefined);
    setSaving(true);
    try {
      await createCategory(accessToken, { name: trimmed, kind });
      setName('');
      setError(null);
      setReloadKey((key) => key + 1);
    } catch (caught: unknown) {
      if (!handleSessionProblem(caught)) {
        setError(describeApiError(caught));
      }
    } finally {
      setSaving(false);
    }
  }

  async function toggleArchived(category: Category) {
    setBusyId(category.id);
    setError(null);
    try {
      await updateCategory(accessToken, category.id, { is_archived: !category.is_archived });
      setReloadKey((key) => key + 1);
    } catch (caught: unknown) {
      if (!handleSessionProblem(caught)) {
        setError(describeApiError(caught));
      }
    } finally {
      setBusyId(null);
    }
  }

  if (problem) {
    return <SessionNotice problem={problem} />;
  }

  return (
    <div className="space-y-5">
      <h2 className="text-lg font-semibold">Categories</h2>
      <form
        aria-label="Add category"
        className="grid gap-3 sm:grid-cols-[2fr_1fr_auto] sm:items-start"
        noValidate
        onSubmit={(event) => {
          event.preventDefault();
          void handleCreate();
        }}
      >
        <Field label="Category name" error={nameError}>
          <input
            className={inputClass}
            name="category_name"
            maxLength={80}
            value={name}
            onChange={(event) => {
              setName(event.target.value);
              setError(null);
            }}
          />
        </Field>
        <Field label="Kind">
          <select
            className={inputClass}
            name="category_kind"
            value={kind}
            onChange={(event) => {
              setKind(event.target.value === 'INCOME' ? 'INCOME' : 'EXPENSE');
            }}
          >
            <option value="EXPENSE">Expense</option>
            <option value="INCOME">Income</option>
          </select>
        </Field>
        <div className="sm:pt-6">
          <button type="submit" className={primaryButton} disabled={saving}>
            {saving ? 'Adding…' : 'Add category'}
          </button>
        </div>
      </form>
      <InlineError error={error} />
      {state.kind === 'loading' ? <SkeletonCard label="Loading categories…" lines={3} /> : null}
      {state.kind === 'error' ? (
        <div role="alert" className="text-rose-400">
          <p>Could not load categories: {state.error.message}</p>
          <p className="font-mono text-xs">{state.error.code}</p>
        </div>
      ) : null}
      {state.kind === 'ready' ? (
        <div className="grid gap-4 md:grid-cols-2">
          {GROUPS.map((group) => (
            <CategoryGroup
              key={group.kind}
              title={group.title}
              categories={state.categories.filter((c) => c.kind === group.kind)}
              busyId={busyId}
              onToggleArchived={(category) => {
                void toggleArchived(category);
              }}
            />
          ))}
        </div>
      ) : null}
    </div>
  );
}
