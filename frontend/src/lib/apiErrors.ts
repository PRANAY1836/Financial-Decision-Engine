/** Turn API errors into short, user-facing text (codes stay visible for support). */
import {
  ACCOUNT_ARCHIVED,
  ACCOUNT_NAME_CONFLICT,
  ApiError,
  CATEGORY_NAME_CONFLICT,
  SNAPSHOT_BOUNDARY_IN_FUTURE,
  SNAPSHOT_DATE_MISMATCH,
  isAccountDeletionInProgress,
  isUnauthorized,
} from './apiClient.ts';

const FRIENDLY: Record<string, string> = {
  [SNAPSHOT_BOUNDARY_IN_FUTURE]:
    'That balance is dated in the future. Record balances only for a moment that has already happened.',
  [SNAPSHOT_DATE_MISMATCH]: 'The time you chose does not fall on the chosen date.',
  [ACCOUNT_ARCHIVED]: 'This account is archived. Unarchive it before recording a balance.',
  [ACCOUNT_NAME_CONFLICT]: 'You already have an active account with this name.',
  [CATEGORY_NAME_CONFLICT]: 'You already have an active category of this kind with this name.',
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
