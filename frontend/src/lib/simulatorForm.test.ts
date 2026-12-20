import { describe, expect, it } from 'vitest';

import { EMI_TERMS, purchaseScenario } from '../test/fixtures.ts';
import {
  buildScenarioCreate,
  buildSimulationRequest,
  emptySimulatorForm,
  formFromScenario,
  normalizeRateInput,
  type SimulatorFormValues,
} from './simulatorForm.ts';

const TODAY = '2026-03-15';

function form(overrides: Partial<SimulatorFormValues> = {}): SimulatorFormValues {
  return { ...emptySimulatorForm(TODAY), purchaseAmountInr: '60000', ...overrides };
}

function emiForm(overrides: Partial<SimulatorFormValues> = {}): SimulatorFormValues {
  return form({ withEmi: true, tenureMonths: '6', annualInterestRatePct: '15', ...overrides });
}

function errorKeys(values: SimulatorFormValues): string[] {
  const result = buildSimulationRequest(values);
  return result.ok ? [] : Object.keys(result.errors).sort();
}

describe('simulator form helpers', () => {
  it('starts on today, confirmed income only, cash only and the default horizon', () => {
    expect(emptySimulatorForm(TODAY)).toMatchObject({
      targetDate: TODAY,
      horizonDays: '',
      incomeCertainty: 'CONFIRMED_ONLY',
      withEmi: false,
    });
  });

  it('builds a cash-only request, leaving a blank horizon to the profile default', () => {
    expect(buildSimulationRequest(form({ purchaseAmountInr: ' 60,000 ' }))).toEqual({
      ok: true,
      body: {
        purchase_amount_inr: '60000.00',
        target_date: TODAY,
        income_certainty: 'CONFIRMED_ONLY',
      },
    });
    expect(
      buildSimulationRequest(
        form({
          purchaseAmountInr: '1234.5',
          targetDate: '2026-04-01',
          horizonDays: '60',
          incomeCertainty: 'INCLUDE_ESTIMATED',
        }),
      ),
    ).toEqual({
      ok: true,
      body: {
        purchase_amount_inr: '1234.50',
        target_date: '2026-04-01',
        horizon_days: 60,
        income_certainty: 'INCLUDE_ESTIMATED',
      },
    });
  });

  it('builds EMI terms, leaving a blank down payment and fee to the API defaults', () => {
    expect(
      buildSimulationRequest(
        emiForm({
          emiMode: 'NO_COST_EMI',
          annualInterestRatePct: '015.5',
          applyGstOnInterest: true,
        }),
      ),
    ).toEqual({
      ok: true,
      body: {
        purchase_amount_inr: '60000.00',
        target_date: TODAY,
        income_certainty: 'CONFIRMED_ONLY',
        emi: {
          mode: 'NO_COST_EMI',
          tenure_months: 6,
          annual_interest_rate_pct: '15.5',
          apply_gst_on_interest: true,
        },
      },
    });
    const result = buildSimulationRequest(
      emiForm({ downPaymentInr: '10,000', processingFeeInr: '499', tenureMonths: '120' }),
    );
    expect(result.ok && result.body.emi).toEqual({
      mode: 'REDUCING_BALANCE',
      tenure_months: 120,
      annual_interest_rate_pct: '15',
      down_payment_inr: '10000.00',
      processing_fee_inr: '499.00',
      apply_gst_on_interest: false,
    });
  });

  it('ignores the EMI fields while the EMI is switched off', () => {
    const result = buildSimulationRequest(
      form({ tenureMonths: 'abc', annualInterestRatePct: '999' }),
    );
    expect(result.ok && result.body.emi).toBeUndefined();
  });

  it('rejects a missing price, a bad date and an out-of-range horizon', () => {
    expect(
      errorKeys(form({ purchaseAmountInr: '0', targetDate: '1999-12-31', horizonDays: '366' })),
    ).toEqual(['horizonDays', 'purchaseAmountInr', 'targetDate']);
    expect(errorKeys(form({ purchaseAmountInr: '' }))).toEqual(['purchaseAmountInr']);
    expect(errorKeys(form({ purchaseAmountInr: '12.345' }))).toEqual(['purchaseAmountInr']);
    expect(errorKeys(form({ targetDate: '' }))).toEqual(['targetDate']);
  });

  it.each(['0', '366', '30.5', 'abc', '-1', '1000'])('rejects a horizon of %s', (horizon) => {
    expect(errorKeys(form({ horizonDays: horizon }))).toEqual(['horizonDays']);
  });

  it.each([
    ['tenureMonths', { tenureMonths: '0' }],
    ['tenureMonths', { tenureMonths: '121' }],
    ['tenureMonths', { tenureMonths: '6.5' }],
    ['tenureMonths', { tenureMonths: '' }],
    ['annualInterestRatePct', { annualInterestRatePct: '100.001' }],
    ['annualInterestRatePct', { annualInterestRatePct: '101' }],
    ['annualInterestRatePct', { annualInterestRatePct: '1.2345' }],
    ['annualInterestRatePct', { annualInterestRatePct: '-1' }],
    ['annualInterestRatePct', { annualInterestRatePct: '' }],
    ['downPaymentInr', { downPaymentInr: '60000' }],
    ['downPaymentInr', { downPaymentInr: '70000.00' }],
    ['downPaymentInr', { downPaymentInr: '-1' }],
    ['processingFeeInr', { processingFeeInr: '1.234' }],
  ] as const)('rejects EMI terms with a bad %s (%o)', (field, overrides) => {
    expect(errorKeys(emiForm(overrides))).toEqual([field]);
  });

  it('accepts a down payment just below the price, comparing exact paise', () => {
    const result = buildSimulationRequest(emiForm({ downPaymentInr: '59999.99' }));
    expect(result.ok && result.body.emi?.down_payment_inr).toBe('59999.99');
  });

  it('normalizes rates from 0 to 100 with at most three decimals', () => {
    expect(normalizeRateInput('0')).toBe('0');
    expect(normalizeRateInput(' 00.5 ')).toBe('0.5');
    expect(normalizeRateInput('100')).toBe('100');
    expect(normalizeRateInput('100.000')).toBe('100.000');
    expect(normalizeRateInput('100.001')).toBeNull();
    expect(normalizeRateInput('12.')).toBeNull();
    expect(normalizeRateInput('1e2')).toBeNull();
  });

  it('needs a name only to save, and keeps the evaluation errors alongside', () => {
    expect(buildScenarioCreate(form({ title: '  Laptop ' }))).toEqual({
      ok: true,
      body: {
        title: 'Laptop',
        purchase_amount_inr: '60000.00',
        target_date: TODAY,
        income_certainty: 'CONFIRMED_ONLY',
      },
    });
    const missing = buildScenarioCreate(form({ title: ' ', purchaseAmountInr: '' }));
    expect(!missing.ok && Object.keys(missing.errors).sort()).toEqual([
      'purchaseAmountInr',
      'title',
    ]);
    const long = buildScenarioCreate(form({ title: 'x'.repeat(161) }));
    expect(!long.ok && long.errors.title).toMatch(/160 characters/);
  });

  it('loads a saved scenario into the form and rebuilds exactly its inputs', () => {
    const scenario = purchaseScenario({
      emi: EMI_TERMS,
      horizon_days: 30,
      income_certainty: 'INCLUDE_ESTIMATED',
    });
    const values = formFromScenario(scenario);
    expect(values).toMatchObject({
      title: 'Laptop',
      purchaseAmountInr: '60000.00',
      horizonDays: '30',
      withEmi: true,
      annualInterestRatePct: '15.000',
      processingFeeInr: '500.00',
    });
    expect(buildScenarioCreate(values)).toEqual({
      ok: true,
      body: {
        title: 'Laptop',
        purchase_amount_inr: '60000.00',
        target_date: '2026-03-17',
        horizon_days: 30,
        income_certainty: 'INCLUDE_ESTIMATED',
        emi: { ...EMI_TERMS },
      },
    });
    expect(formFromScenario(purchaseScenario())).toMatchObject({
      withEmi: false,
      tenureMonths: '',
      emiMode: 'REDUCING_BALANCE',
    });
  });
});
