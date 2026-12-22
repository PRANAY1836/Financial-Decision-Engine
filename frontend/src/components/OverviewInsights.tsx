import { useEffect, useState, type ReactNode } from 'react';

import {
  listBudgets,
  listCategories,
  listOccurrences,
  listTransactions,
  type Budget,
  type Occurrence,
} from '../lib/apiClient.ts';
import { formatINR } from '../lib/formatters.ts';
import { formatDay } from '../lib/stsView.ts';
import {
  addDays,
  monthOf,
  percentOf,
  spendByCategory,
  TONE_TEXT_CLASS,
  utilizationTone,
  type SpendSlice,
} from '../lib/uiMath.ts';
import { RecurringIcon, BudgetsIcon, TransactionsIcon } from './icons.tsx';
import { useNav } from '../nav/navContext.ts';
import { EmptyState, ProgressBar, SkeletonBlock } from './ui.tsx';

type Load<T> = { kind: 'loading' } | { kind: 'ready'; data: T } | { kind: 'unavailable' };

function useLoad<T>(load: (signal: AbortSignal) => Promise<T>, key: string): Load<T> {
  const [state, setState] = useState<{ key: string; value: Load<T> }>({
    key,
    value: { kind: 'loading' },
  });
  useEffect(() => {
    const controller = new AbortController();
    load(controller.signal)
      .then((data) => {
        setState({ key, value: { kind: 'ready', data } });
      })
      .catch(() => {
        // Insights are supplementary: the Safe-to-Spend above never depends on them, and
        // session problems are already surfaced by the primary request.
        if (!controller.signal.aborted) {
          setState({ key, value: { kind: 'unavailable' } });
        }
      });
    return () => {
      controller.abort();
    };
    // `load` is rebuilt every render; `key` identifies the inputs.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  return state.key === key ? state.value : { kind: 'loading' };
}

function InsightCard({
  title,
  headingId,
  children,
}: {
  title: string;
  headingId: string;
  children: ReactNode;
}) {
  return (
    <section
      aria-labelledby={headingId}
      className="rounded-xl border border-line bg-card shadow-xs p-5 transition-colors duration-150 hover:border-slate-300"
    >
      <h3 id={headingId} className="mb-3 text-sm font-semibold text-slate-800">
        {title}
      </h3>
      {children}
    </section>
  );
}

function ListSkeleton() {
  return (
    <div role="status" className="space-y-3">
      <span className="sr-only">Loading…</span>
      <SkeletonBlock className="h-4 w-full" />
      <SkeletonBlock className="h-4 w-5/6" />
      <SkeletonBlock className="h-4 w-2/3" />
    </div>
  );
}

const SLICE_COLORS = ['bg-emerald-500', 'bg-sky-500', 'bg-violet-500', 'bg-amber-500', 'bg-rose-500', 'bg-slate-400'];

export function SpendBreakdown({ slices }: { slices: SpendSlice[] }) {
  return (
    <ul aria-label="Spending by category" className="space-y-3">
      {slices.map((slice, index) => (
        <li key={slice.key}>
          <div className="mb-1 flex items-baseline justify-between gap-3 text-sm">
            <span className="truncate text-slate-700">{slice.label}</span>
            <span className="shrink-0 tabular-nums text-slate-900">
              {formatINR(slice.amount)}{' '}
              <span className="text-xs text-slate-500">{slice.share.toFixed(0)}%</span>
            </span>
          </div>
          <div className="h-2 w-full overflow-hidden rounded-full bg-hover">
            <div
              className={`h-full rounded-full transition-[width] duration-500 ease-out ${SLICE_COLORS[index % SLICE_COLORS.length] ?? 'bg-slate-400'}`}
              style={{ width: `${String(Math.max(2, slice.share))}%` }}
            />
          </div>
        </li>
      ))}
    </ul>
  );
}

function CategorySpend({ accessToken, d0 }: { accessToken: string; d0: string }) {
  const nav = useNav();
  const month = monthOf(d0);
  const state = useLoad<SpendSlice[]>(async (signal) => {
    const [transactions, categories] = await Promise.all([
      listTransactions(
        accessToken,
        { fromDate: `${month}-01`, toDate: d0, txnType: 'EXPENSE', limit: 200 },
        signal,
      ),
      listCategories(accessToken, { includeArchived: true, signal }),
    ]);
    const names = new Map(categories.map((c) => [c.id, c.name]));
    return spendByCategory(transactions, names, month);
  }, `spend-${month}`);
  return (
    <InsightCard title="Spending by category" headingId="insight-spend-heading">
      {state.kind === 'loading' ? <ListSkeleton /> : null}
      {state.kind === 'unavailable' ? (
        <p className="text-sm text-slate-500">Spending by category is unavailable right now.</p>
      ) : null}
      {state.kind === 'ready' && state.data.length === 0 ? (
        <EmptyState
          icon={<TransactionsIcon className="h-5 w-5" />}
          title="No spending logged this month"
          description="Log an expense to see where your money goes."
          actionLabel="Log your first expense"
          onAction={nav ? nav.openQuickAdd : null}
        />
      ) : null}
      {state.kind === 'ready' && state.data.length > 0 ? <SpendBreakdown slices={state.data} /> : null}
    </InsightCard>
  );
}

function BudgetProgress({ accessToken, d0 }: { accessToken: string; d0: string }) {
  const nav = useNav();
  const month = monthOf(d0);
  const state = useLoad<Budget[]>((signal) => listBudgets(accessToken, month, signal), `budgets-${month}`);
  return (
    <InsightCard title="Budgets this month" headingId="insight-budgets-heading">
      {state.kind === 'loading' ? <ListSkeleton /> : null}
      {state.kind === 'unavailable' ? (
        <p className="text-sm text-slate-500">Budgets are unavailable right now.</p>
      ) : null}
      {state.kind === 'ready' && state.data.length === 0 ? (
        <EmptyState
          icon={<BudgetsIcon className="h-5 w-5" />}
          title="No budgets set yet"
          description="Set a monthly limit for a category to track your pace."
          actionLabel="Set your first budget"
          onAction={nav ? () => { nav.goTo('budgets'); } : null}
        />
      ) : null}
      {state.kind === 'ready' && state.data.length > 0 ? (
        <ul aria-label="Budget progress" className="space-y-4">
          {state.data.map((budget) => {
            const percent = percentOf(budget.spent_inr, budget.limit_inr) ?? 0;
            const tone = utilizationTone(percent);
            return (
              <li key={budget.id}>
                <div className="mb-1 flex items-baseline justify-between gap-3 text-sm">
                  <span className="truncate text-slate-700">{budget.category_name}</span>
                  <span className={`shrink-0 tabular-nums ${TONE_TEXT_CLASS[tone]}`}>
                    {formatINR(budget.spent_inr)}{' '}
                    <span className="text-xs text-slate-500">of {formatINR(budget.limit_inr)}</span>
                  </span>
                </div>
                <ProgressBar
                  percent={percent}
                  tone={tone}
                  label={`${budget.category_name} budget used`}
                />
              </li>
            );
          })}
        </ul>
      ) : null}
    </InsightCard>
  );
}

function UpcomingRecurring({ accessToken, d0 }: { accessToken: string; d0: string }) {
  const nav = useNav();
  const state = useLoad<Occurrence[]>(
    (signal) =>
      listOccurrences(
        accessToken,
        { fromDate: d0, toDate: addDays(d0, 30), status: 'PENDING', limit: 6 },
        signal,
      ),
    `recurring-${d0}`,
  );
  return (
    <InsightCard title="Upcoming recurring" headingId="insight-recurring-heading">
      {state.kind === 'loading' ? <ListSkeleton /> : null}
      {state.kind === 'unavailable' ? (
        <p className="text-sm text-slate-500">Upcoming items are unavailable right now.</p>
      ) : null}
      {state.kind === 'ready' && state.data.length === 0 ? (
        <EmptyState
          icon={<RecurringIcon className="h-5 w-5" />}
          title="Nothing scheduled in the next 30 days"
          description="Add rent, salary or subscriptions so they count in your Safe-to-Spend."
          actionLabel="Add a recurring item"
          onAction={nav ? () => { nav.goTo('recurring'); } : null}
        />
      ) : null}
      {state.kind === 'ready' && state.data.length > 0 ? (
        <ul aria-label="Upcoming recurring items" className="divide-y divide-line text-sm">
          {state.data.map((occurrence) => (
            <li key={occurrence.id} className="flex items-center justify-between gap-3 py-2">
              <span className="min-w-0">
                <span className="block truncate text-slate-800">{occurrence.title}</span>
                <span className="text-xs text-slate-500">
                  {formatDay(occurrence.expected_date)}
                  {occurrence.is_overdue ? ' · overdue' : ''}
                </span>
              </span>
              <span
                className={`shrink-0 tabular-nums ${occurrence.occurrence_type === 'INCOME' ? 'text-emerald-400' : 'text-slate-900'}`}
              >
                {occurrence.occurrence_type === 'INCOME' ? '+' : ''}
                {formatINR(occurrence.expected_amount_inr)}
              </span>
            </li>
          ))}
        </ul>
      ) : null}
    </InsightCard>
  );
}

/** Spend by category, budget progress and the next recurring items, each loading on its own. */
export function OverviewInsights({ accessToken, d0 }: { accessToken: string; d0: string }) {
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <CategorySpend accessToken={accessToken} d0={d0} />
      <BudgetProgress accessToken={accessToken} d0={d0} />
      <div className="lg:col-span-2">
        <UpcomingRecurring accessToken={accessToken} d0={d0} />
      </div>
    </div>
  );
}
