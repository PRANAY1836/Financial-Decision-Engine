import { describe, expect, it } from 'vitest';

import { emiEvaluation, simulationResponse } from '../test/fixtures.ts';
import { comparisonRows, delayedHeadline, instalments, planOptions } from './simulatorView.ts';

describe('simulator view helpers', () => {
  it('pairs the baseline and the plan day by day, flagging the lookahead', () => {
    const simulation = simulationResponse();
    const rows = comparisonRows(simulation.baseline, simulation.cash_now);
    expect(rows).toHaveLength(15); // 8 horizon days + 7 lookahead days
    expect(rows[2]).toEqual({
      date: '2026-03-17',
      baseline: 95000,
      simulated: 35000,
      baselineInr: '95000.00',
      simulatedInr: '35000.00',
      lookahead: false,
    });
    expect(rows[8]).toMatchObject({
      date: '2026-03-23',
      lookahead: true,
      simulatedInr: '15000.00',
    });
  });

  it('skips days the plan does not cover', () => {
    const simulation = simulationResponse();
    const plan = { ...simulation.cash_now, lookahead_curve: [] };
    expect(comparisonRows(simulation.baseline, plan)).toHaveLength(8);
  });

  it('words the delayed purchase', () => {
    const delayed = simulationResponse().delayed_purchase;
    expect(delayedHeadline(delayed)).toBe('Safe on 17 Mar 2026: no need to wait');
    expect(
      delayedHeadline({ ...delayed, earliest_safe_date: '2026-03-18', delay_days: 1 }),
    ).toBe('Wait 1 day: buy on 18 Mar 2026');
    expect(
      delayedHeadline({ ...delayed, earliest_safe_date: '2026-03-23', delay_days: 6 }),
    ).toBe('Wait 6 days: buy on 23 Mar 2026');
    expect(
      delayedHeadline({ ...delayed, earliest_safe_date: null, delay_days: null, impact: null }),
    ).toBe('Not safe within horizon');
  });

  it('offers only the plans that exist on the chart', () => {
    const cashOnly = planOptions(
      simulationResponse({
        delayed_purchase: {
          requested_date: '2026-03-17',
          earliest_safe_date: null,
          delay_days: null,
          impact: null,
        },
      }),
    );
    expect(planOptions(simulationResponse()).map((option) => option.phrase)).toEqual([
      'cash now',
      'delayed purchase',
      'EMI',
    ]);
    expect(cashOnly.map((option) => [option.key, option.outcome !== null])).toEqual([
      ['cash_now', true],
      ['delayed', false],
      ['emi', false],
    ]);
    const withEmi = planOptions(simulationResponse({ emi: emiEvaluation() }));
    expect(withEmi.every((option) => option.outcome !== null)).toBe(true);
  });

  it('counts instalments in words', () => {
    expect(instalments(0)).toBe('0 instalments');
    expect(instalments(1)).toBe('1 instalment');
    expect(instalments(119)).toBe('119 instalments');
  });
});
