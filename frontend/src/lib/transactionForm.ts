/**
 * Pure helpers for the "Add transaction" and "Transfer" forms (string money, no floats).
 *
 * Amounts stay decimal strings end to end; direction is never sent (the API
 * derives it from the type). Dates are plain calendar dates (YYYY-MM-DD).
 */
import type {
  EditableTxnStatus,
  StandaloneTxnType,
  TransactionCreate,
  TransferCreate,
} from './apiClient.ts';
import { normalizeInrInput } from './profileForm.ts';

const DATE_INPUT = /^\d{4}-\d{2}-\d{2}$/;
const EARLIEST_DATE = '2000-01-01';
const LATEST_DATE = '2999-12-31';
const MAX_TITLE = 160;
const MAX_NOTE = 280;
export const MAX_VOID_REASON = 200;

export interface TransactionFormValues {
  accountId: string;
  txnType: StandaloneTxnType;
  amountInr: string;
  txnDate: string;
  merchantOrTitle: string;
  /** Empty string = uncategorised. */
  categoryId: string;
  status: EditableTxnStatus;
  note: string;
}

export interface TransferFormValues {
  fromAccountId: string;
  toAccountId: string;
  amountInr: string;
  transferDate: string;
  note: string;
}

export type FieldErrors<T> = Partial<Record<keyof T, string>>;
export type BuildResult<T, V> = { ok: true; body: T } | { ok: false; errors: FieldErrors<V> };

export function emptyTransactionForm(today: string, accountId = ''): TransactionFormValues {
  return {
    accountId,
    txnType: 'EXPENSE',
    amountInr: '',
    txnDate: today,
    merchantOrTitle: '',
    categoryId: '',
    status: 'POSTED',
    note: '',
  };
}

export function emptyTransferForm(today: string): TransferFormValues {
  return { fromAccountId: '', toAccountId: '', amountInr: '', transferDate: today, note: '' };
}

/** A positive amount with at most two decimals, as "1234.50"; null when invalid. */
export function positiveAmount(raw: string): string | null {
  const normalized = normalizeInrInput(raw);
  return normalized !== null && /[1-9]/.test(normalized) ? normalized : null;
}

function dateError(value: string): string | undefined {
  if (!DATE_INPUT.test(value) || value < EARLIEST_DATE || value > LATEST_DATE) {
    return 'Choose a date between 2000 and 2999.';
  }
  return undefined;
}

const AMOUNT_ERROR = 'Enter an amount above zero, such as 1250.50 (at most 2 decimal places).';

export function buildTransactionCreate(
  values: TransactionFormValues,
): BuildResult<TransactionCreate, TransactionFormValues> {
  const errors: FieldErrors<TransactionFormValues> = {};
  if (!values.accountId) {
    errors.accountId = 'Choose an account.';
  }
  const amount = positiveAmount(values.amountInr);
  if (amount === null) {
    errors.amountInr = AMOUNT_ERROR;
  }
  const txnDateError = dateError(values.txnDate);
  if (txnDateError) {
    errors.txnDate = txnDateError;
  }
  const title = values.merchantOrTitle.trim();
  if (!title || title.length > MAX_TITLE) {
    errors.merchantOrTitle = `Enter a title of 1 to ${String(MAX_TITLE)} characters.`;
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
      txn_type: values.txnType,
      amount_inr: amount,
      txn_date: values.txnDate,
      merchant_or_title: title,
      status: values.status,
      ...(values.categoryId ? { category_id: values.categoryId } : {}),
      ...(note ? { note } : {}),
    },
  };
}

export function buildTransferCreate(
  values: TransferFormValues,
): BuildResult<TransferCreate, TransferFormValues> {
  const errors: FieldErrors<TransferFormValues> = {};
  if (!values.fromAccountId) {
    errors.fromAccountId = 'Choose the account the money leaves.';
  }
  if (!values.toAccountId) {
    errors.toAccountId = 'Choose the account the money arrives in.';
  } else if (values.toAccountId === values.fromAccountId) {
    errors.toAccountId = 'Choose two different accounts.';
  }
  const amount = positiveAmount(values.amountInr);
  if (amount === null) {
    errors.amountInr = AMOUNT_ERROR;
  }
  const transferDateError = dateError(values.transferDate);
  if (transferDateError) {
    errors.transferDate = transferDateError;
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
      from_account_id: values.fromAccountId,
      to_account_id: values.toAccountId,
      amount_inr: amount,
      transfer_date: values.transferDate,
      ...(note ? { note } : {}),
    },
  };
}

/** Which category kind a standalone type may use (mirrors the API's rule). */
export function categoryKindFor(txnType: StandaloneTxnType): 'EXPENSE' | 'INCOME' {
  return txnType === 'INCOME' ? 'INCOME' : 'EXPENSE';
}
