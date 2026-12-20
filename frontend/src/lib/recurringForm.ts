/**
 * Pure helpers for the Recurring & Upcoming tab (string money, calendar dates).
 *
 * INCOME rules and one-off items always carry a certainty (CONFIRMED or
 * ESTIMATED); EXPENSE ones never send it. The server re-validates everything
 * and is the authority on "today" for manual settlement (profile timezone).
 */
import type {
  Cadence,
  Certainty,
  ManualSettlement,
  RecurringRuleCreate,
  ScheduleType,
} from './apiClient.ts';
import { positiveAmount, type BuildResult, type FieldErrors } from './transactionForm.ts';

const DATE_INPUT = /^\d{4}-\d{2}-\d{2}$/;
const EARLIEST_DATE = '2000-01-01';
const LATEST_DATE = '2999-12-31';
const MAX_TITLE = 160;
export const MAX_NOTE = 280;
const AMOUNT_ERROR = 'Enter an amount above zero, such as 1250.50 (at most 2 decimal places).';

export interface RuleFormValues {
  accountId: string;
  title: string;
  ruleType: ScheduleType;
  amountInr: string;
  cadence: Cadence;
  anchorDate: string;
  /** Empty string = no end date. */
  endDate: string;
  /** Empty string = uncategorised. */
  categoryId: string;
  certainty: Certainty;
  note: string;
}

export interface ManualFormValues {
  settledDate: string;
  amountInr: string;
  note: string;
}

export function emptyRuleForm(today: string, accountId = ''): RuleFormValues {
  return {
    accountId,
    title: '',
    ruleType: 'EXPENSE',
    amountInr: '',
    cadence: 'MONTHLY',
    anchorDate: today,
    endDate: '',
    categoryId: '',
    certainty: 'CONFIRMED',
    note: '',
  };
}

function dateError(value: string): string | undefined {
  if (!DATE_INPUT.test(value) || value < EARLIEST_DATE || value > LATEST_DATE) {
    return 'Choose a date between 2000 and 2999.';
  }
  return undefined;
}

export function buildRuleCreate(
  values: RuleFormValues,
): BuildResult<RecurringRuleCreate, RuleFormValues> {
  const errors: FieldErrors<RuleFormValues> = {};
  if (!values.accountId) {
    errors.accountId = 'Choose an account.';
  }
  const title = values.title.trim();
  if (!title || title.length > MAX_TITLE) {
    errors.title = `Enter a title of 1 to ${String(MAX_TITLE)} characters.`;
  }
  const amount = positiveAmount(values.amountInr);
  if (amount === null) {
    errors.amountInr = AMOUNT_ERROR;
  }
  const anchorError = dateError(values.anchorDate);
  if (anchorError) {
    errors.anchorDate = anchorError;
  }
  if (values.endDate) {
    const endError = dateError(values.endDate);
    if (endError) {
      errors.endDate = endError;
    } else if (!anchorError && values.endDate < values.anchorDate) {
      errors.endDate = 'The end date cannot be before the first date.';
    }
  }
  const note = values.note.trim();
  if (note.length > MAX_NOTE) {
    errors.note = `Use at most ${String(MAX_NOTE)} characters.`;
  }
  if (Object.keys(errors).length > 0 || amount === null) {
    return { ok: false, errors };
  }
  return {
    ok: true,
    body: {
      account_id: values.accountId,
      title,
      rule_type: values.ruleType,
      amount_inr: amount,
      cadence: values.cadence,
      anchor_date: values.anchorDate,
      ...(values.ruleType === 'INCOME' ? { certainty: values.certainty } : {}),
      ...(values.categoryId ? { category_id: values.categoryId } : {}),
      ...(values.endDate ? { end_date: values.endDate } : {}),
      ...(note ? { note } : {}),
    },
  };
}

export function emptyManualForm(today: string, expectedAmountInr: string): ManualFormValues {
  return { settledDate: today, amountInr: expectedAmountInr, note: '' };
}

/** ``today`` is the browser's date: a hint only; the server checks the profile timezone. */
export function buildManualSettlement(
  values: ManualFormValues,
  today: string,
): BuildResult<ManualSettlement, ManualFormValues> {
  const errors: FieldErrors<ManualFormValues> = {};
  const settledDateError = dateError(values.settledDate);
  if (settledDateError) {
    errors.settledDate = settledDateError;
  } else if (values.settledDate > today) {
    errors.settledDate = 'The settlement date cannot be later than today.';
  }
  const amount = positiveAmount(values.amountInr);
  if (amount === null) {
    errors.amountInr = AMOUNT_ERROR;
  }
  const note = values.note.trim();
  if (note.length > MAX_NOTE) {
    errors.note = `Use at most ${String(MAX_NOTE)} characters.`;
  }
  if (Object.keys(errors).length > 0 || amount === null) {
    return { ok: false, errors };
  }
  return {
    ok: true,
    body: {
      settled_date: values.settledDate,
      settled_amount_inr: amount,
      ...(note ? { settlement_note: note } : {}),
    },
  };
}
