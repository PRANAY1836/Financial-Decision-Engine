import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ReferenceArea,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
  type TooltipContentProps,
} from 'recharts';

import type { SimulationOutcome } from '../lib/apiClient.ts';
import { chartPalette, type ChartPalette } from '../lib/chartTheme.ts';
import { formatINR } from '../lib/formatters.ts';
import { comparisonRows, type ComparisonRow } from '../lib/simulatorView.ts';
import { formatDay, formatShortDay } from '../lib/stsView.ts';
import { useTheme } from '../theme.ts';

// Validated categorical slots 1 and 2 (light surface); the buffer is a neutral ink.

const compactInr = new Intl.NumberFormat('en-IN', {
  style: 'currency',
  currency: 'INR',
  notation: 'compact',
  maximumFractionDigits: 1,
});

function Swatch({ color }: { color: string }) {
  return (
    <span
      aria-hidden="true"
      className="mr-1 inline-block h-2 w-2 rounded-full"
      style={{ backgroundColor: color }}
    />
  );
}

function ComparisonTooltip({
  active,
  payload,
  planLabel,
  c,
}: TooltipContentProps & { planLabel: string; c: ChartPalette }) {
  const row = payload[0]?.payload as ComparisonRow | undefined;
  if (!active || !row) {
    return null;
  }
  return (
    <div className="rounded-xl border border-line bg-card px-3 py-2 text-xs shadow-sm">
      <p className="font-medium text-slate-900">
        {formatDay(row.date)}
        {row.lookahead ? ' · cliff lookahead' : ''}
      </p>
      <p className="mt-1 text-slate-700">
        <Swatch color={c.liquid} />
        Without the purchase: {formatINR(row.baselineInr)}
      </p>
      <p className="text-slate-700">
        <Swatch color={c.unencumbered} />
        {planLabel}: {formatINR(row.simulatedInr)}
      </p>
    </div>
  );
}

/** Unencumbered cash (U) without the purchase vs with the chosen plan, day by day. */
export function SimulatorChart({
  baseline,
  plan,
  planLabel,
  planPhrase,
  safetyBufferInr,
}: {
  baseline: SimulationOutcome;
  plan: SimulationOutcome;
  planLabel: string;
  planPhrase: string;
  safetyBufferInr: string;
}) {
  const c = chartPalette(useTheme());
  const rows = comparisonRows(baseline, plan);
  const lookahead = rows.filter((row) => row.lookahead);
  const firstLookahead = lookahead[0];
  const lastLookahead = lookahead[lookahead.length - 1];
  return (
    <figure className="space-y-3">
      <figcaption className="text-sm text-slate-600">
        Lowest unencumbered cash each day (liquid cash minus savings earmarks, outflows counted
        before inflows), without the purchase and with the {planPhrase} plan. The shaded band
        is the 7-day lookahead past your horizon.
      </figcaption>
      <div className="h-72 w-full" data-testid="simulator-chart">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={rows} margin={{ top: 24, right: 16, bottom: 8, left: 8 }}>
            <CartesianGrid stroke={c.grid} vertical={false} />
            <XAxis
              dataKey="date"
              tickFormatter={formatShortDay}
              tick={{ fontSize: 12, fill: c.axis }}
              minTickGap={24}
            />
            <YAxis
              tickFormatter={(value: number) => compactInr.format(value)}
              tick={{ fontSize: 12, fill: c.axis }}
              width={72}
            />
            {firstLookahead && lastLookahead ? (
              <ReferenceArea
                x1={firstLookahead.date}
                x2={lastLookahead.date}
                fill={c.band}
                fillOpacity={0.8}
                label={{ value: 'Lookahead', position: 'top', fill: c.axis, fontSize: 12 }}
              />
            ) : null}
            <ReferenceLine
              y={Number(safetyBufferInr)}
              stroke={c.buffer}
              strokeDasharray="6 4"
              label={{
                value: `Safety buffer ${formatINR(safetyBufferInr)}`,
                position: 'insideBottomLeft',
                fill: c.axis,
                fontSize: 12,
              }}
            />
            <Tooltip
              content={(props: TooltipContentProps) => (
                <ComparisonTooltip {...props} planLabel={planLabel} c={c} />
              )}
            />
            <Legend
              itemSorter="dataKey"
              wrapperStyle={{ fontSize: 12 }}
              formatter={(value: string) => <span style={{ color: c.legend }}>{value}</span>}
            />
            <Line
              type="stepAfter"
              dataKey="baseline"
              name="Without the purchase (U)"
              stroke={c.liquid}
              strokeWidth={2}
              dot={false}
              activeDot={{ r: 4 }}
              isAnimationActive={false}
            />
            <Line
              type="stepAfter"
              dataKey="simulated"
              name={`${planLabel} (U)`}
              stroke={c.unencumbered}
              strokeWidth={2}
              dot={false}
              activeDot={{ r: 4 }}
              isAnimationActive={false}
            />
          </LineChart>
        </ResponsiveContainer>
      </div>
      <details className="text-sm">
        <summary className="cursor-pointer text-slate-700">Show the numbers as a table</summary>
        <div className="mt-2 max-h-64 overflow-auto">
          <table className="w-full text-left text-xs">
            <caption className="sr-only">Unencumbered cash without and with the purchase</caption>
            <thead className="text-slate-500">
              <tr>
                <th className="py-1 pr-3 font-medium">Date</th>
                <th className="py-1 pr-3 text-right font-medium">Without the purchase (U)</th>
                <th className="py-1 pr-3 text-right font-medium">{planLabel} (U)</th>
                <th className="py-1 font-medium">Window</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.date} className="border-t border-slate-100">
                  <td className="py-1 pr-3">{formatDay(row.date)}</td>
                  <td className="py-1 pr-3 text-right tabular-nums">
                    {formatINR(row.baselineInr)}
                  </td>
                  <td className="py-1 pr-3 text-right tabular-nums">
                    {formatINR(row.simulatedInr)}
                  </td>
                  <td className="py-1 text-slate-500">{row.lookahead ? 'Lookahead' : 'Horizon'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </figure>
  );
}
