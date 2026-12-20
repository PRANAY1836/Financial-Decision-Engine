/**
 * Pure helpers for the Simulator tab (Milestone 8): the purchase form, the request bodies
 * built from it, and loading a saved scenario back into the form.
 *
 * Money stays a decimal string end to end. The one comparison the form makes (the down
 * payment must be below the price) is done on whole paise with BigInt, which is exact; the
 * API checks every rule again and does all the arithmetic.
 */
import type {
  EmiMode,
  EmiTermsInput,
  IncomeCertainty,
  PurchaseScenario,
  ScenarioCreate,
  SimulationRequest,
} from './apiClient.ts';
import { normalizeInrInput } from './profileForm.ts';
import { positiveAmount, type BuildResult, type FieldErrors } from './transactionForm.ts';

export const MAX_SCENARIO_TITLE = 160;
export const MAX_HORIZON_DAYS = 365;
export const MAX_TENURE_MONTHS = 120;
export const MAX_RATE_PCT = 100;

const DATE_INPUT = /^\d{4}-\d{2}-\d{2}$/;
const EARLIEST_DATE = '2000-01-01';
const LATEST_DATE = '2999-12-31';
const WHOLE_NUMBER = /^\d{1,3}$/;
/** 0..100 with at most three decimals, as NUMERIC(6,3) stores it. */
const RATE_INPUT = /^(\d{1,3})(?:\.(\d{1,3}))?$/;
const HORIZON_ERROR =
  `Enter 1 to ${String(MAX_HORIZON_DAYS)} days, or leave it blank for your default.`;

export interface SimulatorFormValues {
  /** Needed only to save the scenario. */
  title: string;
  purchaseAmountInr: string;
  targetDate: string;
  /** Empty string = the profile's default horizon. */
  horizonDays: string;
  incomeCertainty: IncomeCertainty;
  withEmi: boolean;
  emiMode: EmiMode;
  /** Empty string = no down payment. */
  downPaymentInr: string;
  tenureMonths: string;
  annualInterestRatePct: string;
  /** Empty string = no processing fee. */
  processingFeeInr: string;
  applyGstOnInterest: boolean;
}

export type SimulatorFieldErrors = FieldErrors<SimulatorFormValues>;

export function emptySimulatorForm(today: string): SimulatorFormValues {
  return {
    title: '',
    purchaseAmountInr: '',
    targetDate: today,
    horizonDays: '',
    incomeCertainty: 'CONFIRMED_ONLY',
    withEmi: false,
    emiMode: 'REDUCING_BALANCE',
    downPaymentInr: '',
    tenureMonths: '',
    annualInterestRatePct: '',
    processingFeeInr: '',
    applyGstOnInterest: false,
  };
}

/** Whole paise of a normalized "1234.50" string: exact, never a float. */
function paise(amount: string): bigint {
  return BigInt(amount.replace('.', ''));
}

function wholeNumber(raw: string, min: number, max: number): number | null {
  const text = raw.trim();
  if (!WHOLE_NUMBER.test(text)) {
    return null;
  }
  const value = Number.parseInt(text, 10);
  return value >= min && value <= max ? value : null;
}

/** "15" -> "15", "010.50" -> "10.50"; null outside 0..100 or past three decimals. */
export function normalizeRateInput(raw: string): string | null {
  const match = RATE_INPUT.exec(raw.trim());
  if (!match) {
    return null;
  }
  const whole = (match[1] ?? '0').replace(/^0+(?=\d)/, '');
  const fraction = match[2] ?? '';
  const wholeValue = Number.parseInt(whole, 10);
  if (wholeValue > MAX_RATE_PCT || (wholeValue === MAX_RATE_PCT && /[1-9]/.test(fraction))) {
    return null;
  }
  return fraction ? `${whole}.${fraction}` : whole;
}

/** An optional non-negative amount: '' -> undefined (the API default 0.00), else "1234.50". */
function optionalAmount(raw: string): string | undefined | null {
  if (raw.trim() === '') {
    return undefined;
  }
  return normalizeInrInput(raw);
}

function buildEmi(
  values: SimulatorFormValues,
  amount: string | null,
  errors: SimulatorFieldErrors,
): EmiTermsInput | null {
  const tenure = wholeNumber(values.tenureMonths, 1, MAX_TENURE_MONTHS);
  if (tenure === null) {
    errors.tenureMonths = `Enter a tenure from 1 to ${String(MAX_TENURE_MONTHS)} months.`;
  }
  const rate = normalizeRateInput(values.annualInterestRatePct);
  if (rate === null) {
    errors.annualInterestRatePct =
      'Enter a yearly rate from 0 to 100, such as 15 or 10.5 (at most 3 decimal places).';
  }
  const down = optionalAmount(values.downPaymentInr);
  if (down === null) {
    errors.downPaymentInr =
      'Enter an amount such as 10000 (at most 2 decimal places), or leave it blank.';
  } else if (down !== undefined && amount !== null && paise(down) >= paise(amount)) {
    errors.downPaymentInr = 'The down payment must be less than the price.';
  }
  const fee = optionalAmount(values.processingFeeInr);
  if (fee === null) {
    errors.processingFeeInr =
      'Enter an amount such as 499 (at most 2 decimal places), or leave it blank.';
  }
  if (tenure === null || rate === null || down === null || fee === null) {
    return null;
  }
  return {
    mode: values.emiMode,
    tenure_months: tenure,
    annual_interest_rate_pct: rate,
    ...(down !== undefined ? { down_payment_inr: down } : {}),
    ...(fee !== undefined ? { processing_fee_inr: fee } : {}),
    apply_gst_on_interest: values.applyGstOnInterest,
  };
}

/** The stateless evaluation body; the title is not part of it. */
export function buildSimulationRequest(
  values: SimulatorFormValues,
): BuildResult<SimulationRequest, SimulatorFormValues> {
  const errors: SimulatorFieldErrors = {};
  const amount = positiveAmount(values.purchaseAmountInr);
  if (amount === null) {
    errors.purchaseAmountInr =
      'Enter a price above zero, such as 60000 (at most 2 decimal places).';
  }
  const targetDate = values.targetDate;
  if (!DATE_INPUT.test(targetDate) || targetDate < EARLIEST_DATE || targetDate > LATEST_DATE) {
    errors.targetDate = 'Choose the date you plan to buy.';
  }
  let horizon: number | undefined;
  if (values.horizonDays.trim() !== '') {
    const parsed = wholeNumber(values.horizonDays, 1, MAX_HORIZON_DAYS);
    if (parsed === null) {
      errors.horizonDays = HORIZON_ERROR;
    } else {
      horizon = parsed;
    }
  }
  const emi = values.withEmi ? buildEmi(values, amount, errors) : undefined;
  if (Object.keys(errors).length > 0 || amount === null || emi === null) {
    return { ok: false, errors };
  }
  return {
    ok: true,
    body: {
      purchase_amount_inr: amount,
      target_date: targetDate,
      ...(horizon !== undefined ? { horizon_days: horizon } : {}),
      income_certainty: values.incomeCertainty,
      ...(emi !== undefined ? { emi } : {}),
    },
  };
}

/** The evaluation body plus the title the scenario is saved under. */
export function buildScenarioCreate(
  values: SimulatorFormValues,
): BuildResult<ScenarioCreate, SimulatorFormValues> {
  const request = buildSimulationRequest(values);
  const errors: SimulatorFieldErrors = request.ok ? {} : { ...request.errors };
  const title = values.title.trim();
  if (!title) {
    errors.title = 'Name the purchase to save it, such as "Laptop".';
  } else if (title.length > MAX_SCENARIO_TITLE) {
    errors.title = `Keep the name to ${String(MAX_SCENARIO_TITLE)} characters.`;
  }
  if (!request.ok || Object.keys(errors).length > 0) {
    return { ok: false, errors };
  }
  return { ok: true, body: { title, ...request.body } };
}

/** A saved scenario back in the form, exactly as it was stored. */
export function formFromScenario(scenario: PurchaseScenario): SimulatorFormValues {
  const emi = scenario.emi;
  return {
    title: scenario.title,
    purchaseAmountInr: scenario.purchase_amount_inr,
    targetDate: scenario.target_date,
    horizonDays: String(scenario.horizon_days),
    incomeCertainty: scenario.income_certainty,
    withEmi: emi !== null,
    emiMode: emi?.mode ?? 'REDUCING_BALANCE',
    downPaymentInr: emi?.down_payment_inr ?? '',
    tenureMonths: emi ? String(emi.tenure_months) : '',
    annualInterestRatePct: emi?.annual_interest_rate_pct ?? '',
    processingFeeInr: emi?.processing_fee_inr ?? '',
    applyGstOnInterest: emi?.apply_gst_on_interest ?? false,
  };
}
