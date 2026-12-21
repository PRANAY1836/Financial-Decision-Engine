/** Turn API errors into short, user-facing text (codes stay visible for support). */
import {
  ACCOUNT_ARCHIVED,
  ACCOUNT_NAME_CONFLICT,
  ApiError,
  BUDGET_CATEGORY_MUST_BE_EXPENSE,
  CATEGORY_ARCHIVED,
  CATEGORY_KIND_MISMATCH,
  CATEGORY_NAME_CONFLICT,
  CSV_FILE_TOO_LARGE,
  CSV_HEADER_NOT_RECOGNIZED,
  CSV_INVALID_ENCODING,
  CSV_MALFORMED,
  CSV_NO_DATA_ROWS,
  CSV_TOO_MANY_ROWS,
  GOAL_ARCHIVED,
  GOAL_NAME_CONFLICT,
  IDEMPOTENCY_CLAIM_LOST,
  IDEMPOTENCY_CONFLICT,
  IDEMPOTENCY_KEY_REUSED,
  IMPORT_BATCH_ALREADY_COMMITTED,
  INVALID_IDEMPOTENCY_KEY,
  IMPORT_ROW_NOT_IN_BATCH,
  NO_IMPORTABLE_ROWS,
  OCCURRENCE_NOT_PENDING,
  SETTLEMENT_DATE_IN_FUTURE,
  SNAPSHOT_BOUNDARY_IN_FUTURE,
  SNAPSHOT_DATE_MISMATCH,
  TRANSACTION_ALREADY_MATCHED,
  TRANSACTION_ALREADY_VOIDED,
  TRANSACTION_TYPE_MISMATCH,
  TRANSACTION_VOIDED,
  TRANSFER_ALREADY_VOIDED,
  TRANSFER_INTEGRITY_VIOLATION,
  TRANSFER_MANAGED_SEPARATELY,
  isAccountDeletionInProgress,
  isUnauthorized,
} from './apiClient.ts';

const FRIENDLY: Record<string, string> = {
  [SNAPSHOT_BOUNDARY_IN_FUTURE]:
    'That balance is dated in the future. Record balances only for a moment that has already happened.',
  [SNAPSHOT_DATE_MISMATCH]: 'The time you chose does not fall on the chosen date.',
  [ACCOUNT_ARCHIVED]:
    'This account is archived. Unarchive it before recording a balance, adding transactions or scheduling items.',
  [ACCOUNT_NAME_CONFLICT]: 'You already have an active account with this name.',
  [CATEGORY_NAME_CONFLICT]: 'You already have an active category of this kind with this name.',
  [CATEGORY_ARCHIVED]: 'That category is archived. Choose an active category.',
  [CATEGORY_KIND_MISMATCH]:
    'That category does not fit this type: expenses and refunds use expense categories, income uses income categories.',
  [TRANSFER_MANAGED_SEPARATELY]: 'This is part of a transfer. Void the transfer instead.',
  [TRANSACTION_VOIDED]: 'This transaction is voided and can no longer be edited.',
  [TRANSACTION_ALREADY_VOIDED]: 'This transaction is already voided.',
  [TRANSFER_ALREADY_VOIDED]: 'This transfer is already voided.',
  [TRANSFER_INTEGRITY_VIOLATION]:
    'The transfer could not be saved consistently, so nothing was changed. Please try again.',
  [BUDGET_CATEGORY_MUST_BE_EXPENSE]: 'Budgets can only be set for expense categories.',
  [OCCURRENCE_NOT_PENDING]: 'This item is already settled or skipped.',
  [TRANSACTION_ALREADY_MATCHED]: 'That transaction already settles another scheduled item.',
  [TRANSACTION_TYPE_MISMATCH]:
    'Only a transaction of the same type can settle this item (expense for expense, income for income).',
  [SETTLEMENT_DATE_IN_FUTURE]: 'The settlement date cannot be later than today.',
  [GOAL_NAME_CONFLICT]: 'You already have an active savings goal with this name.',
  [GOAL_ARCHIVED]: 'This goal is archived. Unarchive it before changing its allocations.',
  [CSV_FILE_TOO_LARGE]: 'That file is larger than 2 MB. Split it into smaller files.',
  [CSV_TOO_MANY_ROWS]: 'That file has more than 2,000 rows. Split it into smaller files.',
  [CSV_INVALID_ENCODING]: 'That file is not UTF-8 text. Export it again as CSV (UTF-8).',
  [CSV_MALFORMED]: 'That file is not valid CSV (check for unbalanced quotes).',
  [CSV_HEADER_NOT_RECOGNIZED]:
    'The header row needs a date column, a description column, and an amount (or debit and credit) column.',
  [CSV_NO_DATA_ROWS]: 'That file has a header but no rows to import.',
  [IMPORT_BATCH_ALREADY_COMMITTED]: 'This import was already committed.',
  [IMPORT_ROW_NOT_IN_BATCH]:
    'A row you chose to skip is not part of this import. Reload and try again.',
  [NO_IMPORTABLE_ROWS]: 'There are no valid rows left to import.',
  [IDEMPOTENCY_CONFLICT]:
    'This request is still being processed. Wait a moment, then check before trying again.',
  [IDEMPOTENCY_KEY_REUSED]:
    'This retry does not match the original request, so nothing was changed. Start a new one.',
  [IDEMPOTENCY_CLAIM_LOST]:
    'Another attempt took over this request, so this one changed nothing. Reload to see the result.',
  [INVALID_IDEMPOTENCY_KEY]: 'The request carried an invalid retry key. Please try again.',
  VALIDATION_ERROR: 'Some values were not accepted. Check the form and try again.',
  NOT_FOUND: 'This item no longer exists.',
};

export interface DescribedError {
  message: string;
  code: string;
  requestId: string | null;
}

export function describeApiError(error: unknown): DescribedError {
  if (error instanceof ApiError) {
    return {
      message: FRIENDLY[error.code] ?? error.message,
      code: error.code,
      requestId: error.requestId,
    };
  }
  return { message: 'Unexpected error.', code: 'UNKNOWN', requestId: null };
}

export type SessionProblem = 'locked' | 'expired' | null;

/** 403 ACCOUNT_DELETION_IN_PROGRESS and 401 replace the whole panel; other errors stay inline. */
export function sessionProblem(error: unknown): SessionProblem {
  if (isAccountDeletionInProgress(error)) {
    return 'locked';
  }
  if (isUnauthorized(error)) {
    return 'expired';
  }
  return null;
}
