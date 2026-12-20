/**
 * Pure helpers for the Savings tab: goal and allocation forms, and the progress bar.
 *
 * Money stays a decimal string end to end; the bar only reads the integer part
 * of the API's two-decimal ``progress_pct`` (which may exceed 100).
 */
import type { AllocationCreate, SavingsGoalCreate } from './apiClient.ts';
import { positiveAmount, type BuildResult, type FieldErrors } from './transactionForm.ts';

const DATE_INPUT = /^\d{4}-\d{2}-\d{2}$/;
const EARLIEST_DATE = '2000-01-01';
const LATEST_DATE = '2999-12-31';
export const MAX_GOAL_NAME = 120;
const MAX_NOTE = 280;

export interface GoalFormValues {
  name: string;
  targetAmountInr: string;
  /** Empty string = no target date. */
  targetDate: string;
  /** Empty string = no dedicated account. */
  dedicatedAccountId: string;
  note: string;
}

export interface AllocationFormValues {
  allocationDate: string;
  amountInr: string;
  /** Empty string = no source account. */
  sourceAccountId: string;
  note: string;
}

export function emptyGoalForm(): GoalFormValues {
  return {
    name: '',
    targetAmountInr: '',
    targetDate: '',
    dedicatedAccountId: '',
    note: '',
  };
}

export function emptyAllocationForm(today: string): AllocationFormValues {
  return {
    allocationDate: today,
    amountInr: '',
    sourceAccountId: '',
    note: '',
  };
}

function isDate(value: string): boolean {
  return DATE_INPUT.test(value) && value >= EARLIEST_DATE && value <= LATEST_DATE;
}

const DATE_ERROR = 'Choose a date between 2000 and 2999.';
const NOTE_ERROR = `Keep the note to ${String(MAX_NOTE)} characters.`;

export function buildGoalCreate(
  values: GoalFormValues,
): BuildResult<SavingsGoalCreate, GoalFormValues> {
  const errors: FieldErrors<GoalFormValues> = {};
  const name = values.name.trim();
  if (!name) {
    errors.name = 'Give the goal a name.';
  } else if (name.length > MAX_GOAL_NAME) {
    errors.name = `Keep the name to ${String(MAX_GOAL_NAME)} characters.`;
  }
  const amount = positiveAmount(values.targetAmountInr);
  if (amount === null) {
    errors.targetAmountInr =
      'Enter a target above zero, such as 100000 (at most 2 decimal places).';
  }
  if (values.targetDate && !isDate(values.targetDate)) {
    errors.targetDate = DATE_ERROR;
  }
  const note = values.note.trim();
  if (note.length > MAX_NOTE) {
    errors.note = NOTE_ERROR;
  }
  if (Object.keys(errors).length > 0 || amount === null) {
    return { ok: false, errors };
  }
  return {
    ok: true,
    body: {
      name,
      target_amount_inr: amount,
      ...(values.targetDate ? { target_date: values.targetDate } : {}),
      ...(values.dedicatedAccountId ? { dedicated_account_id: values.dedicatedAccountId } : {}),
      ...(note ? { note } : {}),
    },
  };
}

export function buildAllocationCreate(
  values: AllocationFormValues,
): BuildResult<AllocationCreate, AllocationFormValues> {
  const errors: FieldErrors<AllocationFormValues> = {};
  if (!isDate(values.allocationDate)) {
    errors.allocationDate = DATE_ERROR;
  }
  const amount = positiveAmount(values.amountInr);
  if (amount === null) {
    errors.amountInr = 'Enter an amount above zero, such as 5000 (at most 2 decimal places).';
  }
  const note = values.note.trim();
  if (note.length > MAX_NOTE) {
    errors.note = NOTE_ERROR;
  }
  if (Object.keys(errors).length > 0 || amount === null) {
    return { ok: false, errors };
  }
  return {
    ok: true,
    body: {
      allocation_date: values.allocationDate,
      amount_inr: amount,
      ...(values.sourceAccountId ? { source_account_id: values.sourceAccountId } : {}),
      ...(note ? { note } : {}),
    },
  };
}

/** Whole-number part of a "116.67"-style percentage, clamped to 0–100 for drawing. */
export function progressWidthPct(progressPct: string): number {
  const whole = Number.parseInt(progressPct.split('.')[0] ?? '0', 10);
  if (Number.isNaN(whole) || whole < 0) {
    return 0;
  }
  return Math.min(whole, 100);
}
