import type { Theme } from '../theme.ts';

export interface ChartPalette {
  /** Series 1 (liquid cash / baseline). */
  liquid: string;
  /** Series 2 (unencumbered cash / simulated). */
  unencumbered: string;
  /** Dashed safety-buffer reference line. */
  buffer: string;
  grid: string;
  axis: string;
  /** Lookahead band fill. */
  band: string;
  legend: string;
}

const LIGHT: ChartPalette = {
  liquid: '#2563eb',
  unencumbered: '#ea580c',
  buffer: '#6b7280',
  grid: '#e5e7eb',
  axis: '#6b7280',
  band: '#f3f4f6',
  legend: '#374151',
};

const DARK: ChartPalette = {
  liquid: '#60a5fa',
  unencumbered: '#fb923c',
  buffer: '#94a3b8',
  grid: '#1e2633',
  axis: '#94a3b8',
  band: '#161c27',
  legend: '#cbd5e1',
};

/** Recharts takes colours as props, not classes, so each theme has its own validated set. */
export function chartPalette(theme: Theme): ChartPalette {
  return theme === 'dark' ? DARK : LIGHT;
}
