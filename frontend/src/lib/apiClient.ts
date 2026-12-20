/** Minimal typed client for the versioned backend API (/api/v1). */

export const API_V1_PREFIX = '/api/v1';
const DEFAULT_API_BASE_URL = 'http://localhost:8000';

export interface HealthResponse {
  status: 'ok';
  database: 'connected';
  environment: string;
  request_id: string | null;
}

export interface ErrorEnvelope {
  error: {
    code: string;
    message: string;
    details: unknown;
    request_id: string | null;
  };
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string | null;

  constructor(status: number, code: string, message: string, requestId: string | null) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.requestId = requestId;
  }
}

export function getApiBaseUrl(): string {
  const configured = import.meta.env.VITE_API_BASE_URL?.trim();
  return (configured || DEFAULT_API_BASE_URL).replace(/\/+$/, '');
}

function isErrorEnvelope(value: unknown): value is ErrorEnvelope {
  if (typeof value !== 'object' || value === null || !('error' in value)) {
    return false;
  }
  const error: unknown = value.error;
  return (
    typeof error === 'object' &&
    error !== null &&
    'code' in error &&
    typeof error.code === 'string' &&
    'message' in error &&
    typeof error.message === 'string'
  );
}

async function parseJson(response: Response): Promise<unknown> {
  try {
    return (await response.json()) as unknown;
  } catch {
    return null;
  }
}

export interface ApiRequestOptions {
  method?: 'GET' | 'PATCH' | 'POST' | 'PUT' | 'DELETE';
  /** Supabase access token; sent as `Authorization: Bearer <token>`. */
  accessToken?: string;
  body?: unknown;
  signal?: AbortSignal;
}

export async function apiRequest(path: string, options: ApiRequestOptions = {}): Promise<unknown> {
  const { method = 'GET', accessToken, body, signal } = options;
  const headers: Record<string, string> = { Accept: 'application/json' };
  if (accessToken) {
    headers.Authorization = `Bearer ${accessToken}`;
  }
  if (body !== undefined) {
    headers['Content-Type'] = 'application/json';
  }

  let response: Response;
  try {
    response = await fetch(`${getApiBaseUrl()}${API_V1_PREFIX}${path}`, {
      method,
      headers,
      ...(body !== undefined ? { body: JSON.stringify(body) } : {}),
      ...(signal ? { signal } : {}),
    });
  } catch (cause) {
    if (cause instanceof DOMException && cause.name === 'AbortError') {
      throw cause;
    }
    throw new ApiError(0, 'NETWORK_ERROR', 'The API could not be reached.', null);
  }

  const parsed = await parseJson(response);
  if (!response.ok) {
    const headerRequestId = response.headers.get('X-Request-ID');
    if (isErrorEnvelope(parsed)) {
      throw new ApiError(
        response.status,
        parsed.error.code,
        parsed.error.message,
        parsed.error.request_id ?? headerRequestId,
      );
    }
    throw new ApiError(
      response.status,
      'HTTP_ERROR',
      `Unexpected response (HTTP ${String(response.status)}).`,
      headerRequestId,
    );
  }
  return parsed;
}

export function apiGet(path: string, signal?: AbortSignal): Promise<unknown> {
  return apiRequest(path, signal ? { signal } : {});
}

export const ACCOUNT_DELETION_IN_PROGRESS = 'ACCOUNT_DELETION_IN_PROGRESS';

export function isUnauthorized(error: unknown): error is ApiError {
  return error instanceof ApiError && error.status === 401;
}

export function isAccountDeletionInProgress(error: unknown): error is ApiError {
  return (
    error instanceof ApiError && error.status === 403 && error.code === ACCOUNT_DELETION_IN_PROGRESS
  );
}

function isHealthResponse(value: unknown): value is HealthResponse {
  return (
    typeof value === 'object' &&
    value !== null &&
    'status' in value &&
    value.status === 'ok' &&
    'database' in value &&
    value.database === 'connected' &&
    'environment' in value &&
    typeof value.environment === 'string'
  );
}

export async function fetchHealth(signal?: AbortSignal): Promise<HealthResponse> {
  const body = await apiGet('/health', signal);
  if (!isHealthResponse(body)) {
    throw new ApiError(200, 'INVALID_RESPONSE', 'Health response had an unexpected shape.', null);
  }
  return body;
}

// --- /api/v1/me -----------------------------------------------------------------

export type IncomeCertainty = 'CONFIRMED_ONLY' | 'INCLUDE_ESTIMATED';

export interface Profile {
  user_id: string;
  display_name: string | null;
  timezone: string;
  currency_code: 'INR';
  /** Fixed two-decimal string, e.g. "1500.00" (never a float). */
  safety_buffer_inr: string;
  default_horizon_days: number;
  default_income_certainty: IncomeCertainty;
  created_at: string;
  updated_at: string;
}

export interface ProfileUpdate {
  display_name?: string | null;
  timezone?: string;
  /** Decimal string with at most two decimal places, e.g. "2500.50". */
  safety_buffer_inr?: string;
  default_horizon_days?: number;
  default_income_certainty?: IncomeCertainty;
}

function isProfile(value: unknown): value is Profile {
  if (typeof value !== 'object' || value === null) {
    return false;
  }
  const v = value as Record<string, unknown>;
  return (
    typeof v.user_id === 'string' &&
    (v.display_name === null || typeof v.display_name === 'string') &&
    typeof v.timezone === 'string' &&
    v.currency_code === 'INR' &&
    typeof v.safety_buffer_inr === 'string' &&
    /^\d+\.\d{2}$/.test(v.safety_buffer_inr) &&
    typeof v.default_horizon_days === 'number' &&
    (v.default_income_certainty === 'CONFIRMED_ONLY' ||
      v.default_income_certainty === 'INCLUDE_ESTIMATED')
  );
}

function requireProfile(body: unknown): Profile {
  if (!isProfile(body)) {
    throw new ApiError(200, 'INVALID_RESPONSE', 'Profile response had an unexpected shape.', null);
  }
  return body;
}

export async function fetchProfile(accessToken: string, signal?: AbortSignal): Promise<Profile> {
  return requireProfile(await apiRequest('/me', { accessToken, ...(signal ? { signal } : {}) }));
}

export async function updateProfile(accessToken: string, changes: ProfileUpdate): Promise<Profile> {
  return requireProfile(await apiRequest('/me', { method: 'PATCH', accessToken, body: changes }));
}

// --- shared helpers for Milestone 3 resources ---------------------------------------

/** Signed INR amount as a fixed two-decimal string, e.g. "12500.50" or "-250.00". */
const INR_STRING = /^-?\d{1,12}\.\d{2}$/;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null;
}

function isNullableString(value: unknown): value is string | null {
  return value === null || typeof value === 'string';
}

function requireShape<T>(body: unknown, guard: (value: unknown) => value is T, what: string): T {
  if (!guard(body)) {
    throw new ApiError(200, 'INVALID_RESPONSE', `${what} response had an unexpected shape.`, null);
  }
  return body;
}

function requireList<T>(body: unknown, guard: (value: unknown) => value is T, what: string): T[] {
  if (!Array.isArray(body) || !body.every(guard)) {
    throw new ApiError(200, 'INVALID_RESPONSE', `${what} response had an unexpected shape.`, null);
  }
  return body;
}

function withQuery(path: string, params: Record<string, string | boolean | number | undefined>) {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined) {
      search.set(key, String(value));
    }
  }
  const query = search.toString();
  return query ? `${path}?${query}` : path;
}

// --- /api/v1/accounts and balance snapshots --------------------------------------------

export const ACCOUNT_TYPES = ['BANK_SAVINGS', 'BANK_CURRENT', 'CASH', 'WALLET'] as const;
export type AccountType = (typeof ACCOUNT_TYPES)[number];
export const BOUNDARY_MODES = ['START_OF_DAY', 'AS_OF_TIMESTAMP', 'END_OF_DAY'] as const;
export type BoundaryMode = (typeof BOUNDARY_MODES)[number];
export type BalanceBasis = 'AVAILABLE' | 'LEDGER';
export type FreshnessStatus = 'FRESH' | 'WARNING' | 'CRITICAL' | 'MISSING';

export const SNAPSHOT_BOUNDARY_IN_FUTURE = 'SNAPSHOT_BOUNDARY_IN_FUTURE';
export const SNAPSHOT_DATE_MISMATCH = 'SNAPSHOT_DATE_MISMATCH';
export const ACCOUNT_ARCHIVED = 'ACCOUNT_ARCHIVED';
export const ACCOUNT_NAME_CONFLICT = 'ACCOUNT_NAME_CONFLICT';
export const CATEGORY_NAME_CONFLICT = 'CATEGORY_NAME_CONFLICT';

export interface BalanceSnapshot {
  id: string;
  account_id: string;
  /** Fixed two-decimal string (never a float); may be negative for an overdraft. */
  balance_inr: string;
  balance_basis: BalanceBasis;
  boundary_mode: BoundaryMode;
  cutoff_rank: 1 | 2 | 3;
  snapshot_date: string;
  snapshot_time_at: string | null;
  snapshot_timezone: string;
  normalized_effective_at: string;
  note: string | null;
  created_at: string;
}

export interface Account {
  id: string;
  name: string;
  account_type: AccountType;
  currency_code: 'INR';
  is_archived: boolean;
  created_at: string;
  updated_at: string;
  latest_snapshot: BalanceSnapshot | null;
  freshness_status: FreshnessStatus;
  snapshot_age_days: number | null;
}

export interface AccountCreate {
  name: string;
  account_type: AccountType;
}

export interface AccountUpdate {
  name?: string;
  account_type?: AccountType;
  is_archived?: boolean;
}

export interface SnapshotCreate {
  /** Decimal string with at most two decimal places, e.g. "12500.50". */
  balance_inr: string;
  balance_basis: BalanceBasis;
  boundary_mode: BoundaryMode;
  /** Local calendar date (YYYY-MM-DD) in snapshot_timezone. */
  snapshot_date: string;
  /** Required for AS_OF_TIMESTAMP only: an ISO-8601 instant with an offset. */
  snapshot_time_at?: string;
  /** IANA timezone; the API defaults to the profile timezone when omitted. */
  snapshot_timezone?: string;
  note?: string;
}

function isSnapshot(value: unknown): value is BalanceSnapshot {
  if (!isRecord(value)) {
    return false;
  }
  return (
    typeof value.id === 'string' &&
    typeof value.account_id === 'string' &&
    typeof value.balance_inr === 'string' &&
    INR_STRING.test(value.balance_inr) &&
    (value.balance_basis === 'AVAILABLE' || value.balance_basis === 'LEDGER') &&
    (BOUNDARY_MODES as readonly unknown[]).includes(value.boundary_mode) &&
    (value.cutoff_rank === 1 || value.cutoff_rank === 2 || value.cutoff_rank === 3) &&
    typeof value.snapshot_date === 'string' &&
    isNullableString(value.snapshot_time_at) &&
    typeof value.snapshot_timezone === 'string' &&
    typeof value.normalized_effective_at === 'string' &&
    isNullableString(value.note)
  );
}

function isAccount(value: unknown): value is Account {
  if (!isRecord(value)) {
    return false;
  }
  return (
    typeof value.id === 'string' &&
    typeof value.name === 'string' &&
    (ACCOUNT_TYPES as readonly unknown[]).includes(value.account_type) &&
    value.currency_code === 'INR' &&
    typeof value.is_archived === 'boolean' &&
    (value.latest_snapshot === null || isSnapshot(value.latest_snapshot)) &&
    (value.freshness_status === 'FRESH' ||
      value.freshness_status === 'WARNING' ||
      value.freshness_status === 'CRITICAL' ||
      value.freshness_status === 'MISSING') &&
    (value.snapshot_age_days === null || typeof value.snapshot_age_days === 'number')
  );
}

const accountPath = (accountId: string) => `/accounts/${encodeURIComponent(accountId)}`;

export async function listAccounts(
  accessToken: string,
  options: { includeArchived?: boolean; signal?: AbortSignal } = {},
): Promise<Account[]> {
  const path = withQuery('/accounts', {
    include_archived: options.includeArchived ? true : undefined,
  });
  const body = await apiRequest(path, {
    accessToken,
    ...(options.signal ? { signal: options.signal } : {}),
  });
  return requireList(body, isAccount, 'Accounts');
}

export async function getAccount(accessToken: string, accountId: string): Promise<Account> {
  return requireShape(await apiRequest(accountPath(accountId), { accessToken }), isAccount, 'Account');
}

export async function createAccount(accessToken: string, account: AccountCreate): Promise<Account> {
  const body = await apiRequest('/accounts', { method: 'POST', accessToken, body: account });
  return requireShape(body, isAccount, 'Account');
}

export async function updateAccount(
  accessToken: string,
  accountId: string,
  changes: AccountUpdate,
): Promise<Account> {
  const body = await apiRequest(accountPath(accountId), {
    method: 'PATCH',
    accessToken,
    body: changes,
  });
  return requireShape(body, isAccount, 'Account');
}

export async function recordSnapshot(
  accessToken: string,
  accountId: string,
  snapshot: SnapshotCreate,
): Promise<BalanceSnapshot> {
  const body = await apiRequest(`${accountPath(accountId)}/snapshots`, {
    method: 'POST',
    accessToken,
    body: snapshot,
  });
  return requireShape(body, isSnapshot, 'Snapshot');
}

export async function listSnapshots(
  accessToken: string,
  accountId: string,
  options: { limit?: number; signal?: AbortSignal } = {},
): Promise<BalanceSnapshot[]> {
  const path = withQuery(`${accountPath(accountId)}/snapshots`, { limit: options.limit });
  const body = await apiRequest(path, {
    accessToken,
    ...(options.signal ? { signal: options.signal } : {}),
  });
  return requireList(body, isSnapshot, 'Snapshots');
}

// --- /api/v1/categories -------------------------------------------------------------------

export type CategoryKind = 'EXPENSE' | 'INCOME';

export interface Category {
  id: string;
  name: string;
  kind: CategoryKind;
  is_system: boolean;
  is_archived: boolean;
  created_at: string;
  updated_at: string;
}

export interface CategoryUpdate {
  name?: string;
  is_archived?: boolean;
}

function isCategory(value: unknown): value is Category {
  if (!isRecord(value)) {
    return false;
  }
  return (
    typeof value.id === 'string' &&
    typeof value.name === 'string' &&
    (value.kind === 'EXPENSE' || value.kind === 'INCOME') &&
    typeof value.is_system === 'boolean' &&
    typeof value.is_archived === 'boolean'
  );
}

export async function listCategories(
  accessToken: string,
  options: { kind?: CategoryKind; includeArchived?: boolean; signal?: AbortSignal } = {},
): Promise<Category[]> {
  const path = withQuery('/categories', {
    kind: options.kind,
    include_archived: options.includeArchived ? true : undefined,
  });
  const body = await apiRequest(path, {
    accessToken,
    ...(options.signal ? { signal: options.signal } : {}),
  });
  return requireList(body, isCategory, 'Categories');
}

export async function createCategory(
  accessToken: string,
  category: { name: string; kind: CategoryKind },
): Promise<Category> {
  const body = await apiRequest('/categories', { method: 'POST', accessToken, body: category });
  return requireShape(body, isCategory, 'Category');
}

export async function updateCategory(
  accessToken: string,
  categoryId: string,
  changes: CategoryUpdate,
): Promise<Category> {
  const body = await apiRequest(`/categories/${encodeURIComponent(categoryId)}`, {
    method: 'PATCH',
    accessToken,
    body: changes,
  });
  return requireShape(body, isCategory, 'Category');
}

// --- /api/v1/transactions (Milestone 4) ----------------------------------------------

export const TXN_TYPES = ['EXPENSE', 'INCOME', 'REFUND', 'TRANSFER_OUT', 'TRANSFER_IN'] as const;
export type TxnType = (typeof TXN_TYPES)[number];
/** Created and edited directly; transfer legs come only from /transfers. */
export const STANDALONE_TXN_TYPES = ['EXPENSE', 'INCOME', 'REFUND'] as const;
export type StandaloneTxnType = (typeof STANDALONE_TXN_TYPES)[number];
export type TxnDirection = 'DEBIT' | 'CREDIT';
export const TXN_STATUSES = ['POSTED', 'PENDING', 'VOIDED'] as const;
export type TxnStatus = (typeof TXN_STATUSES)[number];
export type EditableTxnStatus = Exclude<TxnStatus, 'VOIDED'>;

export const CATEGORY_ARCHIVED = 'CATEGORY_ARCHIVED';
export const CATEGORY_KIND_MISMATCH = 'CATEGORY_KIND_MISMATCH';
export const TRANSFER_MANAGED_SEPARATELY = 'TRANSFER_MANAGED_SEPARATELY';
export const TRANSACTION_VOIDED = 'TRANSACTION_VOIDED';
export const TRANSACTION_ALREADY_VOIDED = 'TRANSACTION_ALREADY_VOIDED';
export const TRANSFER_ALREADY_VOIDED = 'TRANSFER_ALREADY_VOIDED';
export const TRANSFER_INTEGRITY_VIOLATION = 'TRANSFER_INTEGRITY_VIOLATION';

/** Positive INR amount as a fixed two-decimal string. */
const POSITIVE_INR_STRING = /^\d{1,12}\.\d{2}$/;

export interface Transaction {
  id: string;
  account_id: string;
  category_id: string | null;
  transfer_id: string | null;
  txn_type: TxnType;
  /** Derived by the API from txn_type, never sent by the client. */
  direction: TxnDirection;
  /** Fixed two-decimal string, always positive; direction carries the sign. */
  amount_inr: string;
  txn_date: string;
  txn_time_at: string | null;
  merchant_or_title: string;
  note: string | null;
  status: TxnStatus;
  voided_at: string | null;
  void_reason: string | null;
  created_at: string;
  updated_at: string;
}

export interface TransactionCreate {
  account_id: string;
  txn_type: StandaloneTxnType;
  /** Decimal string with at most two decimal places, greater than zero. */
  amount_inr: string;
  /** YYYY-MM-DD. */
  txn_date: string;
  merchant_or_title: string;
  category_id?: string;
  txn_time_at?: string;
  note?: string;
  status?: EditableTxnStatus;
}

export interface TransactionUpdate {
  amount_inr?: string;
  category_id?: string | null;
  txn_date?: string;
  txn_time_at?: string | null;
  merchant_or_title?: string;
  note?: string | null;
  status?: EditableTxnStatus;
}

export interface TransactionFilters {
  accountId?: string;
  categoryId?: string;
  txnType?: TxnType;
  status?: TxnStatus;
  fromDate?: string;
  toDate?: string;
  includeVoided?: boolean;
  /** 1–200, API default 50. */
  limit?: number;
  offset?: number;
}

function isPositiveInr(value: unknown): value is string {
  return typeof value === 'string' && POSITIVE_INR_STRING.test(value);
}

function isTransaction(value: unknown): value is Transaction {
  if (!isRecord(value)) {
    return false;
  }
  return (
    typeof value.id === 'string' &&
    typeof value.account_id === 'string' &&
    isNullableString(value.category_id) &&
    isNullableString(value.transfer_id) &&
    (TXN_TYPES as readonly unknown[]).includes(value.txn_type) &&
    (value.direction === 'DEBIT' || value.direction === 'CREDIT') &&
    isPositiveInr(value.amount_inr) &&
    typeof value.txn_date === 'string' &&
    isNullableString(value.txn_time_at) &&
    typeof value.merchant_or_title === 'string' &&
    isNullableString(value.note) &&
    (TXN_STATUSES as readonly unknown[]).includes(value.status) &&
    isNullableString(value.voided_at) &&
    isNullableString(value.void_reason)
  );
}

const transactionPath = (transactionId: string) =>
  `/transactions/${encodeURIComponent(transactionId)}`;

export async function listTransactions(
  accessToken: string,
  filters: TransactionFilters = {},
  signal?: AbortSignal,
): Promise<Transaction[]> {
  const path = withQuery('/transactions', {
    account_id: filters.accountId,
    category_id: filters.categoryId,
    txn_type: filters.txnType,
    status: filters.status,
    from_date: filters.fromDate,
    to_date: filters.toDate,
    include_voided: filters.includeVoided ? true : undefined,
    limit: filters.limit,
    offset: filters.offset,
  });
  const body = await apiRequest(path, { accessToken, ...(signal ? { signal } : {}) });
  return requireList(body, isTransaction, 'Transactions');
}

export async function getTransaction(
  accessToken: string,
  transactionId: string,
): Promise<Transaction> {
  const body = await apiRequest(transactionPath(transactionId), { accessToken });
  return requireShape(body, isTransaction, 'Transaction');
}

export async function createTransaction(
  accessToken: string,
  transaction: TransactionCreate,
): Promise<Transaction> {
  const body = await apiRequest('/transactions', {
    method: 'POST',
    accessToken,
    body: transaction,
  });
  return requireShape(body, isTransaction, 'Transaction');
}

export async function updateTransaction(
  accessToken: string,
  transactionId: string,
  changes: TransactionUpdate,
): Promise<Transaction> {
  const body = await apiRequest(transactionPath(transactionId), {
    method: 'PATCH',
    accessToken,
    body: changes,
  });
  return requireShape(body, isTransaction, 'Transaction');
}

/** Voids (never deletes) a standalone transaction; transfer legs go through voidTransfer. */
export async function voidTransaction(
  accessToken: string,
  transactionId: string,
  voidReason?: string,
): Promise<Transaction> {
  const body = await apiRequest(`${transactionPath(transactionId)}/void`, {
    method: 'POST',
    accessToken,
    ...(voidReason ? { body: { void_reason: voidReason } } : {}),
  });
  return requireShape(body, isTransaction, 'Transaction');
}

// --- /api/v1/transfers (Milestone 4) ----------------------------------------------------

export type TransferStatus = 'POSTED' | 'VOIDED';

export interface Transfer {
  id: string;
  from_account_id: string;
  to_account_id: string;
  amount_inr: string;
  transfer_date: string;
  transfer_time_at: string | null;
  note: string | null;
  status: TransferStatus;
  voided_at: string | null;
  out_transaction_id: string | null;
  in_transaction_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface TransferCreate {
  from_account_id: string;
  to_account_id: string;
  amount_inr: string;
  transfer_date: string;
  transfer_time_at?: string;
  note?: string;
}

function isTransfer(value: unknown): value is Transfer {
  if (!isRecord(value)) {
    return false;
  }
  return (
    typeof value.id === 'string' &&
    typeof value.from_account_id === 'string' &&
    typeof value.to_account_id === 'string' &&
    isPositiveInr(value.amount_inr) &&
    typeof value.transfer_date === 'string' &&
    isNullableString(value.transfer_time_at) &&
    isNullableString(value.note) &&
    (value.status === 'POSTED' || value.status === 'VOIDED') &&
    isNullableString(value.voided_at) &&
    isNullableString(value.out_transaction_id) &&
    isNullableString(value.in_transaction_id)
  );
}

export async function listTransfers(
  accessToken: string,
  options: { includeVoided?: boolean; limit?: number; offset?: number; signal?: AbortSignal } = {},
): Promise<Transfer[]> {
  const path = withQuery('/transfers', {
    include_voided: options.includeVoided ? true : undefined,
    limit: options.limit,
    offset: options.offset,
  });
  const body = await apiRequest(path, {
    accessToken,
    ...(options.signal ? { signal: options.signal } : {}),
  });
  return requireList(body, isTransfer, 'Transfers');
}

/** Creates the transfer and both legs atomically. */
export async function createTransfer(
  accessToken: string,
  transfer: TransferCreate,
): Promise<Transfer> {
  const body = await apiRequest('/transfers', { method: 'POST', accessToken, body: transfer });
  return requireShape(body, isTransfer, 'Transfer');
}

/** Voids the transfer and both legs atomically. */
export async function voidTransfer(
  accessToken: string,
  transferId: string,
  voidReason?: string,
): Promise<Transfer> {
  const body = await apiRequest(`/transfers/${encodeURIComponent(transferId)}/void`, {
    method: 'POST',
    accessToken,
    ...(voidReason ? { body: { void_reason: voidReason } } : {}),
  });
  return requireShape(body, isTransfer, 'Transfer');
}

// --- snapshot transaction decisions (Milestone 4) ---------------------------------------

export type SnapshotDecision = 'INCLUDED_IN_SNAPSHOT' | 'EXCLUDED_FROM_SNAPSHOT';

export interface SnapshotTransactionDecision {
  id: string;
  account_id: string;
  snapshot_id: string;
  transaction_id: string;
  decision: SnapshotDecision;
  reason: string | null;
  created_at: string;
  updated_at: string;
}

function isDecision(value: unknown): value is SnapshotTransactionDecision {
  if (!isRecord(value)) {
    return false;
  }
  return (
    typeof value.id === 'string' &&
    typeof value.account_id === 'string' &&
    typeof value.snapshot_id === 'string' &&
    typeof value.transaction_id === 'string' &&
    (value.decision === 'INCLUDED_IN_SNAPSHOT' || value.decision === 'EXCLUDED_FROM_SNAPSHOT') &&
    isNullableString(value.reason)
  );
}

const decisionsPath = (accountId: string, snapshotId: string) =>
  `${accountPath(accountId)}/snapshots/${encodeURIComponent(snapshotId)}/decisions`;

export async function listSnapshotDecisions(
  accessToken: string,
  accountId: string,
  snapshotId: string,
): Promise<SnapshotTransactionDecision[]> {
  const body = await apiRequest(decisionsPath(accountId, snapshotId), { accessToken });
  return requireList(body, isDecision, 'Decisions');
}

/** Records (or replaces) whether a transaction is already reflected in a snapshot. */
export async function recordSnapshotDecision(
  accessToken: string,
  key: { accountId: string; snapshotId: string; transactionId: string },
  decision: { decision: SnapshotDecision; reason?: string },
): Promise<SnapshotTransactionDecision> {
  const path = `${decisionsPath(key.accountId, key.snapshotId)}/${encodeURIComponent(key.transactionId)}`;
  const body = await apiRequest(path, { method: 'PUT', accessToken, body: decision });
  return requireShape(body, isDecision, 'Decision');
}

// --- /api/v1/budgets (Milestone 5) ------------------------------------------------------

export const BUDGET_CATEGORY_MUST_BE_EXPENSE = 'BUDGET_CATEGORY_MUST_BE_EXPENSE';

export interface Budget {
  id: string;
  category_id: string;
  category_name: string;
  /** "YYYY-MM". */
  month: string;
  month_start: string;
  limit_inr: string;
  /** Non-voided expenses minus non-voided refunds; negative when refunds exceed spending. */
  spent_inr: string;
  remaining_inr: string;
  /** spent / limit × 100 as a two-decimal string, e.g. "116.68". */
  utilization_pct: string;
  is_over_budget: boolean;
  created_at: string;
  updated_at: string;
}

const PERCENT_STRING = /^-?\d+\.\d{2}$/;

function isBudget(value: unknown): value is Budget {
  if (!isRecord(value)) {
    return false;
  }
  return (
    typeof value.id === 'string' &&
    typeof value.category_id === 'string' &&
    typeof value.category_name === 'string' &&
    typeof value.month === 'string' &&
    typeof value.month_start === 'string' &&
    isPositiveInr(value.limit_inr) &&
    typeof value.spent_inr === 'string' &&
    INR_STRING.test(value.spent_inr) &&
    typeof value.remaining_inr === 'string' &&
    INR_STRING.test(value.remaining_inr) &&
    typeof value.utilization_pct === 'string' &&
    PERCENT_STRING.test(value.utilization_pct) &&
    typeof value.is_over_budget === 'boolean'
  );
}

export async function listBudgets(
  accessToken: string,
  month: string,
  signal?: AbortSignal,
): Promise<Budget[]> {
  const body = await apiRequest(withQuery('/budgets', { month }), {
    accessToken,
    ...(signal ? { signal } : {}),
  });
  return requireList(body, isBudget, 'Budgets');
}

/** Creates or replaces the monthly limit for one EXPENSE category. */
export async function setBudget(
  accessToken: string,
  categoryId: string,
  month: string,
  limitInr: string,
): Promise<Budget> {
  const path = `/budgets/${encodeURIComponent(categoryId)}/${encodeURIComponent(month)}`;
  const body = await apiRequest(path, { method: 'PUT', accessToken, body: { limit_inr: limitInr } });
  return requireShape(body, isBudget, 'Budget');
}

export async function deleteBudget(accessToken: string, budgetId: string): Promise<void> {
  await apiRequest(`/budgets/${encodeURIComponent(budgetId)}`, { method: 'DELETE', accessToken });
}

// --- /api/v1/recurring-rules and /api/v1/occurrences (Milestone 5) ----------------------

export const CADENCES = ['WEEKLY', 'BIWEEKLY', 'MONTHLY', 'QUARTERLY', 'YEARLY'] as const;
export type Cadence = (typeof CADENCES)[number];
export type ScheduleType = 'EXPENSE' | 'INCOME';
export const CERTAINTIES = ['CONFIRMED', 'ESTIMATED'] as const;
export type Certainty = (typeof CERTAINTIES)[number];
export const OCCURRENCE_STATUSES = [
  'PENDING',
  'SKIPPED',
  'SETTLED_WITH_TXN',
  'SETTLED_MANUAL_NO_TXN',
] as const;
export type OccurrenceStatus = (typeof OCCURRENCE_STATUSES)[number];
export type MatchBand = 'HIGH' | 'MEDIUM' | 'LOW';

export const OCCURRENCE_NOT_PENDING = 'OCCURRENCE_NOT_PENDING';
export const TRANSACTION_ALREADY_MATCHED = 'TRANSACTION_ALREADY_MATCHED';
export const TRANSACTION_TYPE_MISMATCH = 'TRANSACTION_TYPE_MISMATCH';
export const SETTLEMENT_DATE_IN_FUTURE = 'SETTLEMENT_DATE_IN_FUTURE';

export interface RecurringRule {
  id: string;
  account_id: string;
  category_id: string | null;
  title: string;
  rule_type: ScheduleType;
  amount_inr: string;
  certainty: Certainty | null;
  cadence: Cadence;
  anchor_date: string;
  end_date: string | null;
  is_active: boolean;
  note: string | null;
  created_at: string;
  updated_at: string;
}

export interface MaterializationSummary {
  created: number;
  updated: number;
  skipped: number;
}

export interface RecurringRuleWriteResult extends RecurringRule {
  materialized: MaterializationSummary;
}

export interface RecurringRuleCreate {
  account_id: string;
  title: string;
  rule_type: ScheduleType;
  amount_inr: string;
  cadence: Cadence;
  anchor_date: string;
  category_id?: string;
  /** Required for INCOME, never sent for EXPENSE. */
  certainty?: Certainty;
  end_date?: string;
  note?: string;
}

export interface RecurringRuleUpdate {
  account_id?: string;
  category_id?: string | null;
  title?: string;
  amount_inr?: string;
  certainty?: Certainty;
  cadence?: Cadence;
  anchor_date?: string;
  end_date?: string | null;
  is_active?: boolean;
  note?: string | null;
}

export interface Occurrence {
  id: string;
  rule_id: string | null;
  account_id: string;
  category_id: string | null;
  title: string;
  occurrence_type: ScheduleType;
  expected_date: string;
  expected_amount_inr: string;
  certainty: Certainty | null;
  status: OccurrenceStatus;
  matched_transaction_id: string | null;
  settled_date: string | null;
  settled_amount_inr: string | null;
  /** Captured by the server (profile timezone) on manual settlement. */
  settlement_timezone: string | null;
  settled_at: string | null;
  settlement_note: string | null;
  /** PENDING and dated before today in the profile timezone. */
  is_overdue: boolean;
  created_at: string;
  updated_at: string;
}

export interface OccurrenceCreate {
  account_id: string;
  title: string;
  occurrence_type: ScheduleType;
  expected_date: string;
  expected_amount_inr: string;
  category_id?: string;
  certainty?: Certainty;
}

export interface OccurrenceFilters {
  fromDate?: string;
  toDate?: string;
  status?: OccurrenceStatus;
  occurrenceType?: ScheduleType;
  accountId?: string;
  ruleId?: string;
  /** 1–200, API default 50. */
  limit?: number;
  offset?: number;
}

export interface MatchCandidate {
  transaction: Transaction;
  /** Deterministic 0–100 score; only candidates scoring 40 or more are returned. */
  score: number;
  band: MatchBand;
  breakdown: { amount: number; date: number; account: number; category_title: number };
  date_distance_days: number;
  amount_difference_inr: string;
}

export interface ManualSettlement {
  settled_date: string;
  settled_amount_inr: string;
  settlement_note?: string;
}

const isScheduleType = (value: unknown): value is ScheduleType =>
  value === 'EXPENSE' || value === 'INCOME';
const isCertainty = (value: unknown): value is Certainty | null =>
  value === null || (CERTAINTIES as readonly unknown[]).includes(value);
const isNullablePositiveInr = (value: unknown): value is string | null =>
  value === null || isPositiveInr(value);

function isRecurringRule(value: unknown): value is RecurringRule {
  if (!isRecord(value)) {
    return false;
  }
  return (
    typeof value.id === 'string' &&
    typeof value.account_id === 'string' &&
    isNullableString(value.category_id) &&
    typeof value.title === 'string' &&
    isScheduleType(value.rule_type) &&
    isPositiveInr(value.amount_inr) &&
    isCertainty(value.certainty) &&
    (CADENCES as readonly unknown[]).includes(value.cadence) &&
    typeof value.anchor_date === 'string' &&
    isNullableString(value.end_date) &&
    typeof value.is_active === 'boolean' &&
    isNullableString(value.note)
  );
}

function isRuleWriteResult(value: unknown): value is RecurringRuleWriteResult {
  if (!isRecurringRule(value) || !('materialized' in value)) {
    return false;
  }
  const summary: unknown = value.materialized;
  return (
    isRecord(summary) &&
    typeof summary.created === 'number' &&
    typeof summary.updated === 'number' &&
    typeof summary.skipped === 'number'
  );
}

function isOccurrence(value: unknown): value is Occurrence {
  if (!isRecord(value)) {
    return false;
  }
  return (
    typeof value.id === 'string' &&
    isNullableString(value.rule_id) &&
    typeof value.account_id === 'string' &&
    isNullableString(value.category_id) &&
    typeof value.title === 'string' &&
    isScheduleType(value.occurrence_type) &&
    typeof value.expected_date === 'string' &&
    isPositiveInr(value.expected_amount_inr) &&
    isCertainty(value.certainty) &&
    (OCCURRENCE_STATUSES as readonly unknown[]).includes(value.status) &&
    isNullableString(value.matched_transaction_id) &&
    isNullableString(value.settled_date) &&
    isNullablePositiveInr(value.settled_amount_inr) &&
    isNullableString(value.settlement_timezone) &&
    isNullableString(value.settled_at) &&
    isNullableString(value.settlement_note) &&
    typeof value.is_overdue === 'boolean'
  );
}

function isMatchCandidate(value: unknown): value is MatchCandidate {
  if (!isRecord(value) || !isRecord(value.breakdown)) {
    return false;
  }
  return (
    isTransaction(value.transaction) &&
    typeof value.score === 'number' &&
    (value.band === 'HIGH' || value.band === 'MEDIUM' || value.band === 'LOW') &&
    typeof value.breakdown.amount === 'number' &&
    typeof value.breakdown.date === 'number' &&
    typeof value.breakdown.account === 'number' &&
    typeof value.breakdown.category_title === 'number' &&
    typeof value.date_distance_days === 'number' &&
    typeof value.amount_difference_inr === 'string' &&
    INR_STRING.test(value.amount_difference_inr)
  );
}

const rulePath = (ruleId: string) => `/recurring-rules/${encodeURIComponent(ruleId)}`;
const occurrencePath = (occurrenceId: string) => `/occurrences/${encodeURIComponent(occurrenceId)}`;

export async function listRecurringRules(
  accessToken: string,
  options: { includeInactive?: boolean; signal?: AbortSignal } = {},
): Promise<RecurringRule[]> {
  const path = withQuery('/recurring-rules', {
    include_inactive: options.includeInactive ? true : undefined,
  });
  const body = await apiRequest(path, {
    accessToken,
    ...(options.signal ? { signal: options.signal } : {}),
  });
  return requireList(body, isRecurringRule, 'Recurring rules');
}

/** Creates the rule and materializes its PENDING occurrences (about a year ahead). */
export async function createRecurringRule(
  accessToken: string,
  rule: RecurringRuleCreate,
): Promise<RecurringRuleWriteResult> {
  const body = await apiRequest('/recurring-rules', { method: 'POST', accessToken, body: rule });
  return requireShape(body, isRuleWriteResult, 'Recurring rule');
}

/** Updates or deactivates a rule; future PENDING occurrences follow it. */
export async function updateRecurringRule(
  accessToken: string,
  ruleId: string,
  changes: RecurringRuleUpdate,
): Promise<RecurringRuleWriteResult> {
  const body = await apiRequest(rulePath(ruleId), { method: 'PATCH', accessToken, body: changes });
  return requireShape(body, isRuleWriteResult, 'Recurring rule');
}

export async function listOccurrences(
  accessToken: string,
  filters: OccurrenceFilters = {},
  signal?: AbortSignal,
): Promise<Occurrence[]> {
  const path = withQuery('/occurrences', {
    from_date: filters.fromDate,
    to_date: filters.toDate,
    status: filters.status,
    occurrence_type: filters.occurrenceType,
    account_id: filters.accountId,
    rule_id: filters.ruleId,
    limit: filters.limit,
    offset: filters.offset,
  });
  const body = await apiRequest(path, { accessToken, ...(signal ? { signal } : {}) });
  return requireList(body, isOccurrence, 'Occurrences');
}

export async function createOccurrence(
  accessToken: string,
  occurrence: OccurrenceCreate,
): Promise<Occurrence> {
  const body = await apiRequest('/occurrences', { method: 'POST', accessToken, body: occurrence });
  return requireShape(body, isOccurrence, 'Occurrence');
}

/** Scored candidate transactions (best first) for a PENDING occurrence. */
export async function getMatchCandidates(
  accessToken: string,
  occurrenceId: string,
): Promise<MatchCandidate[]> {
  const body = await apiRequest(`${occurrencePath(occurrenceId)}/match-candidates`, {
    accessToken,
  });
  return requireList(body, isMatchCandidate, 'Match candidates');
}

export async function settleWithTransaction(
  accessToken: string,
  occurrenceId: string,
  transactionId: string,
): Promise<Occurrence> {
  const body = await apiRequest(`${occurrencePath(occurrenceId)}/settle-with-transaction`, {
    method: 'POST',
    accessToken,
    body: { transaction_id: transactionId },
  });
  return requireShape(body, isOccurrence, 'Occurrence');
}

/** Settles without a transaction; the server records the profile timezone. */
export async function settleManually(
  accessToken: string,
  occurrenceId: string,
  settlement: ManualSettlement,
): Promise<Occurrence> {
  const body = await apiRequest(`${occurrencePath(occurrenceId)}/settle-manual`, {
    method: 'POST',
    accessToken,
    body: settlement,
  });
  return requireShape(body, isOccurrence, 'Occurrence');
}

export async function skipOccurrence(
  accessToken: string,
  occurrenceId: string,
  note?: string,
): Promise<Occurrence> {
  const body = await apiRequest(`${occurrencePath(occurrenceId)}/skip`, {
    method: 'POST',
    accessToken,
    ...(note ? { body: { settlement_note: note } } : {}),
  });
  return requireShape(body, isOccurrence, 'Occurrence');
}
