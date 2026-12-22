import type { FreshnessStatus } from '../lib/apiClient.ts';

const BADGES: Record<FreshnessStatus, { label: string; className: string; title: string }> = {
  FRESH: {
    label: 'Fresh',
    className: 'bg-emerald-500/20 text-emerald-300 ring-emerald-500/30',
    title: 'Latest balance is less than 7 days old',
  },
  WARNING: {
    label: 'Stale · 7d+',
    className: 'bg-amber-500/20 text-amber-200 ring-amber-500/30',
    title: 'Latest balance is 7 or more days old',
  },
  CRITICAL: {
    label: 'Critical · 30d+',
    className: 'bg-rose-500/20 text-rose-300 ring-rose-500/30',
    title: 'Latest balance is 30 or more days old',
  },
  MISSING: {
    label: 'No snapshot',
    className: 'bg-slate-100 text-slate-700 ring-slate-300',
    title: 'No balance has been recorded yet',
  },
};

export function FreshnessBadge({
  status,
  ageDays,
}: {
  status: FreshnessStatus;
  ageDays: number | null;
}) {
  const badge = BADGES[status];
  const age = ageDays === null ? '' : ` (${String(ageDays)} ${ageDays === 1 ? 'day' : 'days'} old)`;
  return (
    <span
      className={`inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${badge.className}`}
      title={`${badge.title}${age}`}
      data-freshness={status}
    >
      {badge.label}
    </span>
  );
}
