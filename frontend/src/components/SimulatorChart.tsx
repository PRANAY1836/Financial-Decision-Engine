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
import { formatINR } from '../lib/formatters.ts';
import { comparisonRows, type ComparisonRow } from '../lib/simulatorView.ts';
import { formatDay, formatShortDay } from '../lib/stsView.ts';

// Validated categorical slots 1 and 2 (light surface); the buffer is a neutral ink.
const BASELINE_COLOR = '#257de0';
const SIMULATED_COLOR = '#f47230';
const BUFFER_COLOR = '#666666';
const GRID_COLOR = '#e5e7eb';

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
}: TooltipContentProps & { planLabel: string }) {
  const row = payload[0]?.payload as ComparisonRow | undefined;
  if (!active || !row) {
    return null;
  }
  return (
    <div className="rounded-md border border-slate-200 bg-white px-3 py-2 text-xs shadow-sm">
      <p className="font-medium text-slate-900">
        {formatDay(row.date)}
        {row.lookahead ? ' · cliff lookahead' : ''}
      </p>
      <p className="mt-1 text-slate-700">
        <Swatch color={BASELINE_COLOR} />
        Without the purchase: {formatINR(row.baselineInr)}
      </p>
      <p className="text-slate-700">
        <Swatch color={SIMULATED_COLOR} />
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
            <CartesianGrid stroke={GRID_COLOR} vertical={false} />
            <XAxis
              dataKey="date"
              tickFormatter={formatShortDay}
              tick={{ fontSize: 12, fill: '#475569' }}
              minTickGap={24}
            />
            <YAxis
              tickFormatter={(value: number) => compactInr.format(value)}
              tick={{ fontSize: 12, fill: '#475569' }}
              width={72}
            />
            {firstLookahead && lastLookahead ? (
              <ReferenceArea
                x1={firstLookahead.date}
                x2={lastLookahead.date}
                fill="#f1f5f9"
                fillOpacity={0.8}
                label={{ value: 'Lookahead', position: 'top', fill: '#475569', fontSize: 12 }}
              />
            ) : null}
            <ReferenceLine
              y={Number(safetyBufferInr)}
              stroke={BUFFER_COLOR}
              strokeDasharray="6 4"
              label={{
                value: `Safety buffer ${formatINR(safetyBufferInr)}`,
                position: 'insideBottomLeft',
                fill: '#475569',
                fontSize: 12,
              }}
            />
            <Tooltip
              content={(props: TooltipContentProps) => (
                <ComparisonTooltip {...props} planLabel={planLabel} />
              )}
            />
            <Legend
              itemSorter="dataKey"
              wrapperStyle={{ fontSize: 12 }}
              formatter={(value: string) => <span style={{ color: '#334155' }}>{value}</span>}
            />
            <Line
              type="stepAfter"
              dataKey="baseline"
              name="Without the purchase (U)"
              stroke={BASELINE_COLOR}
              strokeWidth={2}
              dot={false}
              activeDot={{ r: 4 }}
              isAnimationActive={false}
            />
            <Line
              type="stepAfter"
              dataKey="simulated"
              name={`${planLabel} (U)`}
              stroke={SIMULATED_COLOR}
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
