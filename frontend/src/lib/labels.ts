/** Human-readable labels for API enums. */
import type {
  AccountType,
  AllocationStatus,
  BalanceBasis,
  BoundaryMode,
  Cadence,
  Certainty,
  ImportRowStatus,
  MatchBand,
  OccurrenceStatus,
  ScheduleType,
  TxnStatus,
  TxnType,
} from './apiClient.ts';

export const ACCOUNT_TYPE_LABELS: Record<AccountType, string> = {
  BANK_SAVINGS: 'Savings account',
  BANK_CURRENT: 'Current account',
  CASH: 'Cash',
  WALLET: 'Wallet',
};

export const BOUNDARY_MODE_LABELS: Record<BoundaryMode, string> = {
  START_OF_DAY: 'Start of day',
  AS_OF_TIMESTAMP: 'At a specific time',
  END_OF_DAY: 'End of day',
};

export const BALANCE_BASIS_LABELS: Record<BalanceBasis, string> = {
  AVAILABLE: 'Available balance',
  LEDGER: 'Ledger balance',
};

export const TXN_TYPE_LABELS: Record<TxnType, string> = {
  EXPENSE: 'Expense',
  INCOME: 'Income',
  REFUND: 'Refund',
  TRANSFER_OUT: 'Transfer out',
  TRANSFER_IN: 'Transfer in',
};

export const TXN_STATUS_LABELS: Record<TxnStatus, string> = {
  POSTED: 'Posted',
  PENDING: 'Pending',
  VOIDED: 'Voided',
};

export const CADENCE_LABELS: Record<Cadence, string> = {
  WEEKLY: 'Weekly',
  BIWEEKLY: 'Every 2 weeks',
  MONTHLY: 'Monthly',
  QUARTERLY: 'Quarterly',
  YEARLY: 'Yearly',
};

export const CERTAINTY_LABELS: Record<Certainty, string> = {
  CONFIRMED: 'Confirmed',
  ESTIMATED: 'Estimated',
};

export const SCHEDULE_TYPE_LABELS: Record<ScheduleType, string> = {
  EXPENSE: 'Expense',
  INCOME: 'Income',
};

export const OCCURRENCE_STATUS_LABELS: Record<OccurrenceStatus, string> = {
  PENDING: 'Pending',
  SKIPPED: 'Skipped',
  SETTLED_WITH_TXN: 'Settled (matched)',
  SETTLED_MANUAL_NO_TXN: 'Settled manually',
};

export const MATCH_BAND_LABELS: Record<MatchBand, string> = {
  HIGH: 'High confidence',
  MEDIUM: 'Medium confidence',
  LOW: 'Low confidence',
};

export const ALLOCATION_STATUS_LABELS: Record<AllocationStatus, string> = {
  PLANNED: 'Planned',
  COMPLETED: 'Completed',
  SKIPPED: 'Skipped',
};

export const IMPORT_ROW_STATUS_LABELS: Record<ImportRowStatus, string> = {
  VALID: 'Valid',
  DUPLICATE: 'Duplicate',
  ERROR: 'Error',
  IMPORTED: 'Imported',
  SKIPPED: 'Skipped',
};
