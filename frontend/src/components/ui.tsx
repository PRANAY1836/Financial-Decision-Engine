import type { ReactNode } from 'react';

import {
  clampPercent,
  ringGeometry,
  TONE_BAR_CLASS,
  TONE_STROKE_CLASS,
  TONE_TEXT_CLASS,
  type Tone,
} from '../lib/uiMath.ts';

/** A shimmering placeholder block. */
export function SkeletonBlock({ className = 'h-4 w-full' }: { className?: string }) {
  return <div aria-hidden="true" className={`animate-pulse rounded-md bg-hover ${className}`} />;
}

/**
 * Dark skeleton for a loading card or list. The `label` stays available to
 * assistive technology (and tests) as visually hidden status text.
 */
export function SkeletonCard({
  label,
  lines = 3,
  className = '',
}: {
  label: string;
  lines?: number;
  className?: string;
}) {
  return (
    <div
      role="status"
      aria-live="polite"
      className={`space-y-3 rounded-xl border border-line bg-card shadow-xs p-5 ${className}`}
    >
      <span className="sr-only">{label}</span>
      <SkeletonBlock className="h-5 w-1/3" />
      {Array.from({ length: lines }, (_, index) => (
        <SkeletonBlock key={index} className={index === lines - 1 ? 'h-4 w-2/3' : 'h-4 w-full'} />
      ))}
    </div>
  );
}

/** A guided empty state: what is missing, and a one-click route to the next step. */
export function EmptyState({
  title,
  description,
  actionLabel,
  onAction,
  icon,
}: {
  title: string;
  description?: ReactNode;
  actionLabel?: string;
  onAction?: (() => void) | null;
  icon?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center rounded-xl border border-dashed border-line bg-inset px-6 py-8 text-center">
      {icon ? (
        <div className="mb-3 flex h-10 w-10 items-center justify-center rounded-full bg-emerald-500/10 text-emerald-400">
          {icon}
        </div>
      ) : null}
      <p className="font-medium text-slate-900">{title}</p>
      {description ? <p className="mt-1 max-w-md text-sm text-slate-500">{description}</p> : null}
      {actionLabel && onAction ? (
        <button
          type="button"
          onClick={onAction}
          className="mt-4 rounded-lg bg-emerald-500 px-4 py-2 text-sm font-semibold text-on-accent transition-colors duration-150 hover:bg-accent-hover"
        >
          {actionLabel}
        </button>
      ) : null}
    </div>
  );
}

/** Horizontal utilisation bar; the fill is clamped to the track, the width animates. */
export function ProgressBar({
  percent,
  tone,
  label,
  className = 'h-2',
}: {
  percent: number;
  tone: Tone;
  label: string;
  className?: string;
}) {
  const width = clampPercent(percent);
  return (
    <div
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={Math.round(width)}
      className={`w-full overflow-hidden rounded-full bg-hover ${className}`}
    >
      <div
        className={`h-full rounded-full transition-[width] duration-500 ease-out ${TONE_BAR_CLASS[tone]}`}
        style={{ width: `${String(width)}%` }}
      />
    </div>
  );
}

/** Circular progress ring with the percentage in the middle. */
export function ProgressRing({
  percent,
  tone,
  label,
  size = 72,
  stroke = 7,
}: {
  percent: number;
  tone: Tone;
  label: string;
  size?: number;
  stroke?: number;
}) {
  const radius = (size - stroke) / 2;
  const { circumference, offset } = ringGeometry(percent, radius);
  const center = size / 2;
  return (
    <div
      role="img"
      aria-label={label}
      className="relative shrink-0"
      style={{ width: size, height: size }}
    >
      <svg width={size} height={size} viewBox={`0 0 ${String(size)} ${String(size)}`} aria-hidden="true">
        <circle cx={center} cy={center} r={radius} fill="none" className="stroke-line" strokeWidth={stroke} />
        <circle
          cx={center}
          cy={center}
          r={radius}
          fill="none"
          className={`${TONE_STROKE_CLASS[tone]} transition-[stroke-dashoffset] duration-500 ease-out`}
          strokeWidth={stroke}
          strokeLinecap="round"
          strokeDasharray={circumference}
          strokeDashoffset={offset}
          transform={`rotate(-90 ${String(center)} ${String(center)})`}
        />
      </svg>
      <span
        className={`absolute inset-0 flex items-center justify-center text-sm font-semibold tabular-nums ${TONE_TEXT_CLASS[tone]}`}
      >
        {String(Math.round(clampPercent(percent)))}%
      </span>
    </div>
  );
}

/** Radial gauge: a ring whose centre carries a caption instead of a percentage. */
export function RadialGauge({
  percent,
  label,
  children,
  size = 132,
}: {
  percent: number;
  label: string;
  children: ReactNode;
  size?: number;
}) {
  const stroke = 10;
  const radius = (size - stroke) / 2;
  const { circumference, offset } = ringGeometry(percent, radius);
  const center = size / 2;
  return (
    <div
      role="img"
      aria-label={label}
      className="relative shrink-0"
      style={{ width: size, height: size }}
    >
      <svg width={size} height={size} viewBox={`0 0 ${String(size)} ${String(size)}`} aria-hidden="true">
        <circle cx={center} cy={center} r={radius} fill="none" className="stroke-emerald-500/15" strokeWidth={stroke} />
        <circle
          cx={center}
          cy={center}
          r={radius}
          fill="none"
          className="stroke-emerald-500 transition-[stroke-dashoffset] duration-700 ease-out"
          strokeWidth={stroke}
          strokeLinecap="round"
          strokeDasharray={circumference}
          strokeDashoffset={offset}
          transform={`rotate(-90 ${String(center)} ${String(center)})`}
        />
      </svg>
      <div className="absolute inset-0 flex flex-col items-center justify-center text-center">{children}</div>
    </div>
  );
}
