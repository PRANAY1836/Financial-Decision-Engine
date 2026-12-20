/** Turn API errors into short, user-facing text (codes stay visible for support). */
import {
  ACCOUNT_ARCHIVED,
  ACCOUNT_NAME_CONFLICT,
  ApiError,
  BUDGET_CATEGORY_MUST_BE_EXPENSE,
  CATEGORY_ARCHIVED,
  CATEGORY_KIND_MISMATCH,
  CATEGORY_NAME_CONFLICT,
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
