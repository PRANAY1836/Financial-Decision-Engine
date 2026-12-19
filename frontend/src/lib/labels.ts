/** Human-readable labels for API enums. */
import type { AccountType, BalanceBasis, BoundaryMode, TxnStatus, TxnType } from './apiClient.ts';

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
