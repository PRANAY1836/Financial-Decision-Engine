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
  /** Sent as-is with its own Content-Type instead of a JSON body (CSV upload). */
  rawBody?: { data: Blob | string; contentType: string };
  signal?: AbortSignal;
  /** Sent as `Idempotency-Key` (Milestone 10): a retry with the same key replays the result. */
  idempotencyKey?: string;
}

export const IDEMPOTENCY_KEY_HEADER = 'Idempotency-Key';
export const IDEMPOTENCY_REPLAYED_HEADER = 'Idempotency-Replayed';
export const INVALID_IDEMPOTENCY_KEY = 'INVALID_IDEMPOTENCY_KEY';
export const IDEMPOTENCY_CONFLICT = 'IDEMPOTENCY_CONFLICT';
export const IDEMPOTENCY_KEY_REUSED = 'IDEMPOTENCY_KEY_REUSED';
export const IDEMPOTENCY_CLAIM_LOST = 'IDEMPOTENCY_CLAIM_LOST';

/** Options for the high-value writes that carry an `Idempotency-Key`. */
export interface WriteOptions {
  /** Reuse a key to retry the same write safely; a fresh `crypto.randomUUID()` by default. */
  idempotencyKey?: string;
}

/** The key a high-value write sends: the caller's, or a new random UUID. */
export function idempotencyKeyFor(options: WriteOptions = {}): string {
  return options.idempotencyKey ?? crypto.randomUUID();
}

export async function apiRequest(path: string, options: ApiRequestOptions = {}): Promise<unknown> {
  const { method = 'GET', accessToken, body, rawBody, signal, idempotencyKey } = options;
  const headers: Record<string, string> = { Accept: 'application/json' };
  if (accessToken) {
    headers.Authorization = `Bearer ${accessToken}`;
  }
  if (idempotencyKey !== undefined) {
    headers[IDEMPOTENCY_KEY_HEADER] = idempotencyKey;
  }
  let payload: BodyInit | undefined;
  if (rawBody !== undefined) {
    headers['Content-Type'] = rawBody.contentType;
    payload = rawBody.data;
  } else if (body !== undefined) {
    headers['Content-Type'] = 'application/json';
    payload = JSON.stringify(body);
  }

  let response: Response;
  try {
    response = await fetch(`${getApiBaseUrl()}${API_V1_PREFIX}${path}`, {
      method,
      headers,
      ...(payload !== undefined ? { body: payload } : {}),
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
  options: WriteOptions = {},
): Promise<BalanceSnapshot> {
  const body = await apiRequest(`${accountPath(accountId)}/snapshots`, {
    method: 'POST',
    accessToken,
    body: snapshot,
    idempotencyKey: idempotencyKeyFor(options),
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
  /** The CSV import that created this transaction (Milestone 6), else null. */
  import_batch_id: string | null;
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
    isNullableString(value.void_reason) &&
    isNullableString(value.import_batch_id)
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
  options: WriteOptions = {},
): Promise<Transaction> {
  const body = await apiRequest('/transactions', {
    method: 'POST',
    accessToken,
    body: transaction,
    idempotencyKey: idempotencyKeyFor(options),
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
  options: WriteOptions = {},
): Promise<Transaction> {
  const body = await apiRequest(`${transactionPath(transactionId)}/void`, {
    method: 'POST',
    accessToken,
    ...(voidReason ? { body: { void_reason: voidReason } } : {}),
    idempotencyKey: idempotencyKeyFor(options),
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
  options: WriteOptions = {},
): Promise<Transfer> {
  const body = await apiRequest('/transfers', {
    method: 'POST',
    accessToken,
    body: transfer,
    idempotencyKey: idempotencyKeyFor(options),
  });
  return requireShape(body, isTransfer, 'Transfer');
}

/** Voids the transfer and both legs atomically. */
export async function voidTransfer(
  accessToken: string,
  transferId: string,
  voidReason?: string,
  options: WriteOptions = {},
): Promise<Transfer> {
  const body = await apiRequest(`/transfers/${encodeURIComponent(transferId)}/void`, {
    method: 'POST',
    accessToken,
    ...(voidReason ? { body: { void_reason: voidReason } } : {}),
    idempotencyKey: idempotencyKeyFor(options),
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
  options: WriteOptions = {},
): Promise<Occurrence> {
  const body = await apiRequest(`${occurrencePath(occurrenceId)}/settle-with-transaction`, {
    method: 'POST',
    accessToken,
    body: { transaction_id: transactionId },
    idempotencyKey: idempotencyKeyFor(options),
  });
  return requireShape(body, isOccurrence, 'Occurrence');
}

/** Settles without a transaction; the server records the profile timezone. */
export async function settleManually(
  accessToken: string,
  occurrenceId: string,
  settlement: ManualSettlement,
  options: WriteOptions = {},
): Promise<Occurrence> {
  const body = await apiRequest(`${occurrencePath(occurrenceId)}/settle-manual`, {
    method: 'POST',
    accessToken,
    body: settlement,
    idempotencyKey: idempotencyKeyFor(options),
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

// --- /api/v1/savings-goals and /api/v1/savings-allocations (Milestone 6) ----------------

export const GOAL_NAME_CONFLICT = 'GOAL_NAME_CONFLICT';
export const GOAL_ARCHIVED = 'GOAL_ARCHIVED';
export const ALLOCATION_STATUSES = ['PLANNED', 'COMPLETED', 'SKIPPED'] as const;
export type AllocationStatus = (typeof ALLOCATION_STATUSES)[number];

export interface SavingsGoal {
  id: string;
  name: string;
  target_amount_inr: string;
  target_date: string | null;
  dedicated_account_id: string | null;
  is_archived: boolean;
  note: string | null;
  /** Sum of PLANNED allocations. */
  planned_total_inr: string;
  /** Sum of COMPLETED allocations. */
  completed_total_inr: string;
  /** PLANNED + COMPLETED (SKIPPED counts nowhere). */
  earmarked_total_inr: string;
  /** earmarked / target × 100, two decimals, not capped at 100. */
  progress_pct: string;
  created_at: string;
  updated_at: string;
}

export interface SavingsGoalCreate {
  name: string;
  target_amount_inr: string;
  target_date?: string;
  dedicated_account_id?: string;
  note?: string;
}

export interface SavingsGoalUpdate {
  name?: string;
  target_amount_inr?: string;
  target_date?: string | null;
  dedicated_account_id?: string | null;
  is_archived?: boolean;
  note?: string | null;
}

export interface SavingsAllocation {
  id: string;
  goal_id: string;
  source_account_id: string | null;
  allocation_mode: 'EARMARK';
  allocation_date: string;
  amount_inr: string;
  status: AllocationStatus;
  note: string | null;
  created_at: string;
  updated_at: string;
}

export interface AllocationCreate {
  allocation_date: string;
  amount_inr: string;
  source_account_id?: string;
  note?: string;
}

export interface AllocationUpdate {
  allocation_date?: string;
  amount_inr?: string;
  source_account_id?: string | null;
  status?: AllocationStatus;
  note?: string | null;
}

const NON_NEGATIVE_INR_STRING = /^\d{1,12}\.\d{2}$/;
const isNonNegativeInr = (value: unknown): value is string =>
  typeof value === 'string' && NON_NEGATIVE_INR_STRING.test(value);

function isSavingsGoal(value: unknown): value is SavingsGoal {
  if (!isRecord(value)) {
    return false;
  }
  return (
    typeof value.id === 'string' &&
    typeof value.name === 'string' &&
    isPositiveInr(value.target_amount_inr) &&
    isNullableString(value.target_date) &&
    isNullableString(value.dedicated_account_id) &&
    typeof value.is_archived === 'boolean' &&
    isNullableString(value.note) &&
    isNonNegativeInr(value.planned_total_inr) &&
    isNonNegativeInr(value.completed_total_inr) &&
    isNonNegativeInr(value.earmarked_total_inr) &&
    typeof value.progress_pct === 'string' &&
    PERCENT_STRING.test(value.progress_pct)
  );
}

function isAllocation(value: unknown): value is SavingsAllocation {
  if (!isRecord(value)) {
    return false;
  }
  return (
    typeof value.id === 'string' &&
    typeof value.goal_id === 'string' &&
    isNullableString(value.source_account_id) &&
    value.allocation_mode === 'EARMARK' &&
    typeof value.allocation_date === 'string' &&
    isPositiveInr(value.amount_inr) &&
    (ALLOCATION_STATUSES as readonly unknown[]).includes(value.status) &&
    isNullableString(value.note)
  );
}

const goalPath = (goalId: string) => `/savings-goals/${encodeURIComponent(goalId)}`;

export async function listSavingsGoals(
  accessToken: string,
  options: { includeArchived?: boolean; signal?: AbortSignal } = {},
): Promise<SavingsGoal[]> {
  const path = withQuery('/savings-goals', {
    include_archived: options.includeArchived ? true : undefined,
  });
  const body = await apiRequest(path, {
    accessToken,
    ...(options.signal ? { signal: options.signal } : {}),
  });
  return requireList(body, isSavingsGoal, 'Savings goals');
}

export async function createSavingsGoal(
  accessToken: string,
  goal: SavingsGoalCreate,
): Promise<SavingsGoal> {
  const body = await apiRequest('/savings-goals', {
    method: 'POST',
    accessToken,
    body: goal,
  });
  return requireShape(body, isSavingsGoal, 'Savings goal');
}

export async function updateSavingsGoal(
  accessToken: string,
  goalId: string,
  changes: SavingsGoalUpdate,
): Promise<SavingsGoal> {
  const body = await apiRequest(goalPath(goalId), {
    method: 'PATCH',
    accessToken,
    body: changes,
  });
  return requireShape(body, isSavingsGoal, 'Savings goal');
}

/** Allocations of one goal, ordered by date (then id). */
export async function listAllocations(
  accessToken: string,
  goalId: string,
  signal?: AbortSignal,
): Promise<SavingsAllocation[]> {
  const body = await apiRequest(`${goalPath(goalId)}/allocations`, {
    accessToken,
    ...(signal ? { signal } : {}),
  });
  return requireList(body, isAllocation, 'Savings allocations');
}

/** Adds a PLANNED EARMARK allocation to an active goal. */
export async function createAllocation(
  accessToken: string,
  goalId: string,
  allocation: AllocationCreate,
): Promise<SavingsAllocation> {
  const body = await apiRequest(`${goalPath(goalId)}/allocations`, {
    method: 'POST',
    accessToken,
    body: allocation,
  });
  return requireShape(body, isAllocation, 'Savings allocation');
}

export async function updateAllocation(
  accessToken: string,
  allocationId: string,
  changes: AllocationUpdate,
): Promise<SavingsAllocation> {
  const body = await apiRequest(`/savings-allocations/${encodeURIComponent(allocationId)}`, {
    method: 'PATCH',
    accessToken,
    body: changes,
  });
  return requireShape(body, isAllocation, 'Savings allocation');
}

// --- /api/v1/imports/csv (Milestone 6) ----------------------------------------------------

/** The server refuses larger files with 413 CSV_FILE_TOO_LARGE. */
export const MAX_CSV_BYTES = 2 * 1024 * 1024;
export const CSV_FILE_TOO_LARGE = 'CSV_FILE_TOO_LARGE';
export const CSV_TOO_MANY_ROWS = 'CSV_TOO_MANY_ROWS';
export const CSV_INVALID_ENCODING = 'CSV_INVALID_ENCODING';
export const CSV_MALFORMED = 'CSV_MALFORMED';
export const CSV_HEADER_NOT_RECOGNIZED = 'CSV_HEADER_NOT_RECOGNIZED';
export const CSV_NO_DATA_ROWS = 'CSV_NO_DATA_ROWS';
export const IMPORT_BATCH_ALREADY_COMMITTED = 'IMPORT_BATCH_ALREADY_COMMITTED';
export const IMPORT_ROW_NOT_IN_BATCH = 'IMPORT_ROW_NOT_IN_BATCH';
export const NO_IMPORTABLE_ROWS = 'NO_IMPORTABLE_ROWS';

export const IMPORT_BATCH_STATUSES = ['PREVIEWED', 'COMMITTED', 'FAILED'] as const;
export type ImportBatchStatus = (typeof IMPORT_BATCH_STATUSES)[number];
export const IMPORT_ROW_STATUSES = ['VALID', 'DUPLICATE', 'ERROR', 'IMPORTED', 'SKIPPED'] as const;
export type ImportRowStatus = (typeof IMPORT_ROW_STATUSES)[number];

export interface ImportBatch {
  id: string;
  account_id: string;
  filename: string;
  file_sha256: string;
  status: ImportBatchStatus;
  total_rows: number;
  valid_rows: number;
  duplicate_rows: number;
  error_rows: number;
  imported_rows: number;
  committed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface ImportRow {
  id: string;
  row_number: number;
  row_fingerprint: string;
  status: ImportRowStatus;
  parsed_txn_date: string | null;
  parsed_txn_type: StandaloneTxnType | null;
  parsed_amount_inr: string | null;
  parsed_merchant_or_title: string | null;
  parsed_category_id: string | null;
  error_message: string | null;
  created_transaction_id: string | null;
}

export interface ImportBatchDetail extends ImportBatch {
  rows: ImportRow[];
}

const isCount = (value: unknown): value is number =>
  typeof value === 'number' && Number.isInteger(value) && value >= 0;

function isImportBatch(value: unknown): value is ImportBatch {
  if (!isRecord(value)) {
    return false;
  }
  return (
    typeof value.id === 'string' &&
    typeof value.account_id === 'string' &&
    typeof value.filename === 'string' &&
    typeof value.file_sha256 === 'string' &&
    (IMPORT_BATCH_STATUSES as readonly unknown[]).includes(value.status) &&
    isCount(value.total_rows) &&
    isCount(value.valid_rows) &&
    isCount(value.duplicate_rows) &&
    isCount(value.error_rows) &&
    isCount(value.imported_rows) &&
    isNullableString(value.committed_at)
  );
}

function isImportRow(value: unknown): value is ImportRow {
  if (!isRecord(value)) {
    return false;
  }
  return (
    typeof value.id === 'string' &&
    isCount(value.row_number) &&
    typeof value.row_fingerprint === 'string' &&
    (IMPORT_ROW_STATUSES as readonly unknown[]).includes(value.status) &&
    isNullableString(value.parsed_txn_date) &&
    (value.parsed_txn_type === null ||
      (STANDALONE_TXN_TYPES as readonly unknown[]).includes(value.parsed_txn_type)) &&
    isNullablePositiveInr(value.parsed_amount_inr) &&
    isNullableString(value.parsed_merchant_or_title) &&
    isNullableString(value.parsed_category_id) &&
    isNullableString(value.error_message) &&
    isNullableString(value.created_transaction_id)
  );
}

function isImportBatchDetail(value: unknown): value is ImportBatchDetail {
  return (
    isImportBatch(value) &&
    'rows' in value &&
    Array.isArray(value.rows) &&
    value.rows.every(isImportRow)
  );
}

const importPath = (batchId: string) => `/imports/csv/${encodeURIComponent(batchId)}`;

/** Step 1: upload the raw file; every row comes back as VALID, DUPLICATE or ERROR. */
export async function previewCsvImport(
  accessToken: string,
  accountId: string,
  file: Blob,
  filename: string,
): Promise<ImportBatchDetail> {
  const path = withQuery('/imports/csv/preview', {
    account_id: accountId,
    filename,
  });
  const body = await apiRequest(path, {
    method: 'POST',
    accessToken,
    rawBody: { data: file, contentType: 'text/csv' },
  });
  return requireShape(body, isImportBatchDetail, 'Import preview');
}

/** Imports, newest first (without their rows). */
export async function listImportBatches(
  accessToken: string,
  signal?: AbortSignal,
): Promise<ImportBatch[]> {
  const body = await apiRequest('/imports/csv', {
    accessToken,
    ...(signal ? { signal } : {}),
  });
  return requireList(body, isImportBatch, 'Imports');
}

export async function getImportBatch(
  accessToken: string,
  batchId: string,
): Promise<ImportBatchDetail> {
  const body = await apiRequest(importPath(batchId), { accessToken });
  return requireShape(body, isImportBatchDetail, 'Import');
}

/** Step 2: every VALID row not in ``skipRowIds`` becomes a POSTED transaction, all or nothing. */
export async function commitCsvImport(
  accessToken: string,
  batchId: string,
  skipRowIds: string[] = [],
  options: WriteOptions = {},
): Promise<ImportBatchDetail> {
  const body = await apiRequest(`${importPath(batchId)}/commit`, {
    method: 'POST',
    accessToken,
    body: { skip_row_ids: skipRowIds },
    idempotencyKey: idempotencyKeyFor(options),
  });
  return requireShape(body, isImportBatchDetail, 'Import');
}

// --- /api/v1/sts (Milestone 7: Safe-to-Spend, dual curves, horizon cliff) --------------

/** Projected amounts are sums: signed and not bounded to NUMERIC(14,2). */
const PROJECTED_INR_STRING = /^-?\d+\.\d{2}$/;
const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

export const STS_HORIZON_PRESETS = [7, 14, 30, 60, 90, 180, 365] as const;
export const STS_DRIVER_KINDS = [
  'SCHEDULED_EXPENSE',
  'FUTURE_TRANSACTION',
  'MANUAL_SETTLEMENT',
  'EARMARK',
] as const;
export type StsDriverKind = (typeof STS_DRIVER_KINDS)[number];

export interface StsCurvePoint {
  date: string;
  opening_liquid_inr: string;
  outflows_inr: string;
  inflows_inr: string;
  trough_liquid_inr: string;
  closing_liquid_inr: string;
  earmarked_cumulative_inr: string;
  trough_unencumbered_inr: string;
  closing_unencumbered_inr: string;
  same_day_collision: boolean;
}

export interface StsBindingDriver {
  kind: StsDriverKind;
  source_id: string;
  account_id: string | null;
  title: string;
  date: string;
  amount_inr: string;
  is_overdue: boolean;
}

export interface StsHorizonCliff {
  triggered: boolean;
  lookahead_days: number;
  lookahead_start_date: string;
  lookahead_end_date: string;
  lookahead_min_unencumbered_inr: string;
  cliff_date: string | null;
  projected_unencumbered_after_sts_inr: string;
  cliff_safe_sts_inr: string;
}

export interface StsAccountSummary {
  account_id: string;
  name: string;
  account_type: string;
  current_liquid_balance_inr: string;
  freshness_status: FreshnessStatus;
  snapshot_age_days: number | null;
  missing_snapshot: boolean;
  anchor_snapshot_id: string | null;
  min_projected_liquid_balance_inr: string;
  min_balance_date: string;
  has_account_shortfall: boolean;
  ambiguous_same_day_txn_ids: string[];
}

export interface StsWarningsSummary {
  missing_snapshot_count: number;
  stale_warning_count: number;
  stale_critical_count: number;
  overdue_expense_count: number;
  severely_overdue_expense_count: number;
  overdue_income_count: number;
  same_day_collision_count: number;
  ambiguous_same_day_txn_count: number;
  account_shortfall_count: number;
}

export interface StsResponse {
  as_of: string;
  d0: string;
  timezone: string;
  horizon_days: number;
  income_certainty: IncomeCertainty;
  includes_estimated_income: boolean;
  safety_buffer_inr: string;
  safe_to_spend_inr: string;
  current_liquid_balance_inr: string;
  current_unencumbered_balance_inr: string;
  total_earmarked_inr: string;
  earmarked_through_horizon_inr: string;
  min_liquid_balance_inr: string;
  min_liquid_balance_date: string;
  min_unencumbered_balance_inr: string;
  binding_trough_date: string;
  binding_drivers: StsBindingDriver[];
  horizon_cliff: StsHorizonCliff;
  account_summaries: StsAccountSummary[];
  warnings_summary: StsWarningsSummary;
  daily_curve: StsCurvePoint[];
  lookahead_curve: StsCurvePoint[];
}

export interface StsQuery {
  horizonDays?: number;
  incomeCertainty?: IncomeCertainty;
  safetyBufferInr?: string;
}

const STS_WARNING_KEYS = [
  'missing_snapshot_count',
  'stale_warning_count',
  'stale_critical_count',
  'overdue_expense_count',
  'severely_overdue_expense_count',
  'overdue_income_count',
  'same_day_collision_count',
  'ambiguous_same_day_txn_count',
  'account_shortfall_count',
] as const;
const FRESHNESS_STATUSES: readonly string[] = ['FRESH', 'WARNING', 'CRITICAL', 'MISSING'];

function isProjectedInr(value: unknown): value is string {
  return typeof value === 'string' && PROJECTED_INR_STRING.test(value);
}

function isIsoDate(value: unknown): value is string {
  return typeof value === 'string' && ISO_DATE.test(value);
}

function isStsCurvePoint(value: unknown): value is StsCurvePoint {
  if (!isRecord(value)) {
    return false;
  }
  return (
    isIsoDate(value.date) &&
    isProjectedInr(value.opening_liquid_inr) &&
    isProjectedInr(value.outflows_inr) &&
    isProjectedInr(value.inflows_inr) &&
    isProjectedInr(value.trough_liquid_inr) &&
    isProjectedInr(value.closing_liquid_inr) &&
    isProjectedInr(value.earmarked_cumulative_inr) &&
    isProjectedInr(value.trough_unencumbered_inr) &&
    isProjectedInr(value.closing_unencumbered_inr) &&
    typeof value.same_day_collision === 'boolean'
  );
}

function isStsBindingDriver(value: unknown): value is StsBindingDriver {
  if (!isRecord(value)) {
    return false;
  }
  return (
    (STS_DRIVER_KINDS as readonly unknown[]).includes(value.kind) &&
    typeof value.source_id === 'string' &&
    isNullableString(value.account_id) &&
    typeof value.title === 'string' &&
    isIsoDate(value.date) &&
    isProjectedInr(value.amount_inr) &&
    typeof value.is_overdue === 'boolean'
  );
}

function isStsHorizonCliff(value: unknown): value is StsHorizonCliff {
  if (!isRecord(value)) {
    return false;
  }
  return (
    typeof value.triggered === 'boolean' &&
    isCount(value.lookahead_days) &&
    isIsoDate(value.lookahead_start_date) &&
    isIsoDate(value.lookahead_end_date) &&
    isProjectedInr(value.lookahead_min_unencumbered_inr) &&
    (value.cliff_date === null || isIsoDate(value.cliff_date)) &&
    isProjectedInr(value.projected_unencumbered_after_sts_inr) &&
    isProjectedInr(value.cliff_safe_sts_inr)
  );
}

function isStsAccountSummary(value: unknown): value is StsAccountSummary {
  if (!isRecord(value)) {
    return false;
  }
  return (
    typeof value.account_id === 'string' &&
    typeof value.name === 'string' &&
    typeof value.account_type === 'string' &&
    isProjectedInr(value.current_liquid_balance_inr) &&
    FRESHNESS_STATUSES.includes(value.freshness_status as string) &&
    (value.snapshot_age_days === null || isCount(value.snapshot_age_days)) &&
    typeof value.missing_snapshot === 'boolean' &&
    isNullableString(value.anchor_snapshot_id) &&
    isProjectedInr(value.min_projected_liquid_balance_inr) &&
    isIsoDate(value.min_balance_date) &&
    typeof value.has_account_shortfall === 'boolean' &&
    Array.isArray(value.ambiguous_same_day_txn_ids) &&
    value.ambiguous_same_day_txn_ids.every((id) => typeof id === 'string')
  );
}

function isStsWarningsSummary(value: unknown): value is StsWarningsSummary {
  return isRecord(value) && STS_WARNING_KEYS.every((key) => isCount(value[key]));
}

function isStsResponse(value: unknown): value is StsResponse {
  if (!isRecord(value)) {
    return false;
  }
  return (
    typeof value.as_of === 'string' &&
    value.as_of.endsWith('Z') &&
    isIsoDate(value.d0) &&
    typeof value.timezone === 'string' &&
    isCount(value.horizon_days) &&
    (value.income_certainty === 'CONFIRMED_ONLY' ||
      value.income_certainty === 'INCLUDE_ESTIMATED') &&
    typeof value.includes_estimated_income === 'boolean' &&
    isProjectedInr(value.safety_buffer_inr) &&
    isProjectedInr(value.safe_to_spend_inr) &&
    isProjectedInr(value.current_liquid_balance_inr) &&
    isProjectedInr(value.current_unencumbered_balance_inr) &&
    isProjectedInr(value.total_earmarked_inr) &&
    isProjectedInr(value.earmarked_through_horizon_inr) &&
    isProjectedInr(value.min_liquid_balance_inr) &&
    isIsoDate(value.min_liquid_balance_date) &&
    isProjectedInr(value.min_unencumbered_balance_inr) &&
    isIsoDate(value.binding_trough_date) &&
    Array.isArray(value.binding_drivers) &&
    value.binding_drivers.every(isStsBindingDriver) &&
    isStsHorizonCliff(value.horizon_cliff) &&
    Array.isArray(value.account_summaries) &&
    value.account_summaries.every(isStsAccountSummary) &&
    isStsWarningsSummary(value.warnings_summary) &&
    Array.isArray(value.daily_curve) &&
    value.daily_curve.length > 0 &&
    value.daily_curve.every(isStsCurvePoint) &&
    Array.isArray(value.lookahead_curve) &&
    value.lookahead_curve.every(isStsCurvePoint)
  );
}

export async function fetchSts(
  accessToken: string,
  query: StsQuery = {},
  signal?: AbortSignal,
): Promise<StsResponse> {
  const path = withQuery('/sts', {
    horizon_days: query.horizonDays,
    income_certainty: query.incomeCertainty,
    safety_buffer_inr: query.safetyBufferInr,
  });
  const body = await apiRequest(path, { accessToken, ...(signal ? { signal } : {}) });
  return requireShape(body, isStsResponse, 'Safe-to-Spend');
}

// --- /api/v1/simulator (Milestone 8: Purchase Impact Simulator) -------------------------

export const EMI_MODES = ['REDUCING_BALANCE', 'FLAT_RATE', 'NO_COST_EMI'] as const;
export type EmiMode = (typeof EMI_MODES)[number];
export const SIMULATION_STATUSES = [
  'SAFE',
  'CLIFF_WARNING',
  'BREACHES_BUFFER',
  'SHORTFALL',
] as const;
export type SimulationStatus = (typeof SIMULATION_STATUSES)[number];
export const INSTALLMENT_WINDOWS = ['HORIZON', 'LOOKAHEAD', 'BEYOND'] as const;
export type InstallmentWindow = (typeof INSTALLMENT_WINDOWS)[number];

export const TARGET_DATE_OUT_OF_RANGE = 'TARGET_DATE_OUT_OF_RANGE';

/** Annual rate as the API sends it: 0.000 .. 100.000, always three decimals. */
const RATE_STRING = /^\d{1,3}\.\d{3}$/;
const MAX_TENURE_MONTHS = 120;

/** EMI terms as stored and echoed by the API (every field present). */
export interface EmiTerms {
  mode: EmiMode;
  tenure_months: number;
  annual_interest_rate_pct: string;
  down_payment_inr: string;
  processing_fee_inr: string;
  apply_gst_on_interest: boolean;
}

/** EMI terms in a request: down payment, fee and GST default to 0.00 / 0.00 / false. */
export interface EmiTermsInput {
  mode: EmiMode;
  tenure_months: number;
  /** Plain decimal string, 0..100 with at most 3 decimals, e.g. "15" or "10.5". */
  annual_interest_rate_pct: string;
  down_payment_inr?: string;
  processing_fee_inr?: string;
  apply_gst_on_interest?: boolean;
}

/** `POST /simulator/evaluate`: omitted horizon / certainty use the profile defaults. */
export interface SimulationRequest {
  purchase_amount_inr: string;
  target_date: string;
  horizon_days?: number;
  income_certainty?: IncomeCertainty;
  emi?: EmiTermsInput;
}

export interface ScenarioCreate extends SimulationRequest {
  title: string;
  notes?: string;
}

export interface PurchaseScenario {
  id: string;
  title: string;
  purchase_amount_inr: string;
  target_date: string;
  horizon_days: number;
  income_certainty: IncomeCertainty;
  emi: EmiTerms | null;
  notes: string | null;
  is_archived: boolean;
  created_at: string;
  updated_at: string;
}

/** One day of a simulated curve: the intraday troughs (outflows before inflows). */
export interface SimulatedPoint {
  date: string;
  trough_liquid_inr: string;
  trough_unencumbered_inr: string;
  same_day_collision: boolean;
}

/** What a plan (or the baseline) does to the bounded window d0 .. d0 + horizon + 7. */
export interface SimulationOutcome {
  min_liquid_balance_inr: string;
  min_liquid_balance_date: string;
  min_unencumbered_balance_inr: string;
  binding_trough_date: string;
  breaches_buffer: boolean;
  horizon_cliff: StsHorizonCliff;
  status: SimulationStatus;
  daily_curve: SimulatedPoint[];
  lookahead_curve: SimulatedPoint[];
}

export interface SimulationBaseline extends SimulationOutcome {
  safe_to_spend_inr: string;
  has_shortfall: boolean;
}

export interface PurchaseImpact extends SimulationOutcome {
  purchase_date: string;
  post_purchase_sts_inr: string;
  causes_shortfall: boolean;
}

export interface DelayedPurchase {
  requested_date: string;
  /** null: no day within the horizon keeps the plan safe. */
  earliest_safe_date: string | null;
  delay_days: number | null;
  impact: PurchaseImpact | null;
}

export interface EmiInstallment {
  number: number;
  due_date: string;
  /** HORIZON / LOOKAHEAD: counted in the liquidity impact; BEYOND: after the window. */
  window: InstallmentWindow;
  opening_principal_inr: string;
  principal_inr: string;
  interest_inr: string;
  installment_inr: string;
  gst_inr: string;
  total_payment_inr: string;
  closing_principal_inr: string;
}

/** The full loan, over its whole tenure (up to 120 months). */
export interface EmiLoan {
  financed_principal_inr: string;
  subvention_discount_inr: string;
  monthly_installment_inr: string;
  installment_count: number;
  first_due_date: string;
  last_due_date: string;
  total_installments_inr: string;
  total_interest_inr: string;
  total_gst_inr: string;
  total_outlay_inr: string;
  extra_cost_over_cash_inr: string;
  schedule: EmiInstallment[];
}

/** The bounded liquidity impact: the upfront payment and instalments due in the window. */
export interface EmiLiquidity extends SimulationOutcome {
  upfront_outflow_inr: string;
  installments_in_horizon_count: number;
  installments_in_lookahead_count: number;
  installments_beyond_window_count: number;
  post_emi_sts_inr: string;
  causes_shortfall: boolean;
}

export interface EmiEvaluation {
  terms: EmiTerms;
  loan: EmiLoan;
  liquidity: EmiLiquidity;
}

export interface SimulationResponse {
  scenario_id: string | null;
  as_of: string;
  d0: string;
  timezone: string;
  horizon_days: number;
  horizon_end_date: string;
  lookahead_end_date: string;
  income_certainty: IncomeCertainty;
  includes_estimated_income: boolean;
  safety_buffer_inr: string;
  purchase_amount_inr: string;
  target_date: string;
  baseline: SimulationBaseline;
  cash_now: PurchaseImpact;
  delayed_purchase: DelayedPurchase;
  emi: EmiEvaluation | null;
}

const isIncomeCertainty = (value: unknown): value is IncomeCertainty =>
  value === 'CONFIRMED_ONLY' || value === 'INCLUDE_ESTIMATED';

const isUtcTimestamp = (value: unknown): value is string =>
  typeof value === 'string' && value.endsWith('Z');

function isEmiTerms(value: unknown): value is EmiTerms {
  if (!isRecord(value)) {
    return false;
  }
  return (
    (EMI_MODES as readonly unknown[]).includes(value.mode) &&
    isCount(value.tenure_months) &&
    value.tenure_months >= 1 &&
    value.tenure_months <= MAX_TENURE_MONTHS &&
    typeof value.annual_interest_rate_pct === 'string' &&
    RATE_STRING.test(value.annual_interest_rate_pct) &&
    isNonNegativeInr(value.down_payment_inr) &&
    isNonNegativeInr(value.processing_fee_inr) &&
    typeof value.apply_gst_on_interest === 'boolean'
  );
}

function isPurchaseScenario(value: unknown): value is PurchaseScenario {
  if (!isRecord(value)) {
    return false;
  }
  return (
    typeof value.id === 'string' &&
    typeof value.title === 'string' &&
    isPositiveInr(value.purchase_amount_inr) &&
    isIsoDate(value.target_date) &&
    isCount(value.horizon_days) &&
    isIncomeCertainty(value.income_certainty) &&
    (value.emi === null || isEmiTerms(value.emi)) &&
    isNullableString(value.notes) &&
    typeof value.is_archived === 'boolean' &&
    isUtcTimestamp(value.created_at) &&
    isUtcTimestamp(value.updated_at)
  );
}

function isSimulatedPoint(value: unknown): value is SimulatedPoint {
  if (!isRecord(value)) {
    return false;
  }
  return (
    isIsoDate(value.date) &&
    isProjectedInr(value.trough_liquid_inr) &&
    isProjectedInr(value.trough_unencumbered_inr) &&
    typeof value.same_day_collision === 'boolean'
  );
}

function isSimulationOutcome(value: unknown): value is SimulationOutcome {
  if (!isRecord(value)) {
    return false;
  }
  return (
    isProjectedInr(value.min_liquid_balance_inr) &&
    isIsoDate(value.min_liquid_balance_date) &&
    isProjectedInr(value.min_unencumbered_balance_inr) &&
    isIsoDate(value.binding_trough_date) &&
    typeof value.breaches_buffer === 'boolean' &&
    isStsHorizonCliff(value.horizon_cliff) &&
    (SIMULATION_STATUSES as readonly unknown[]).includes(value.status) &&
    Array.isArray(value.daily_curve) &&
    value.daily_curve.length > 0 &&
    value.daily_curve.every(isSimulatedPoint) &&
    Array.isArray(value.lookahead_curve) &&
    value.lookahead_curve.every(isSimulatedPoint)
  );
}

function isSimulationBaseline(value: unknown): value is SimulationBaseline {
  return (
    isSimulationOutcome(value) &&
    isRecord(value) &&
    isProjectedInr(value.safe_to_spend_inr) &&
    typeof value.has_shortfall === 'boolean'
  );
}

function isPurchaseImpact(value: unknown): value is PurchaseImpact {
  return (
    isSimulationOutcome(value) &&
    isRecord(value) &&
    isIsoDate(value.purchase_date) &&
    isProjectedInr(value.post_purchase_sts_inr) &&
    typeof value.causes_shortfall === 'boolean'
  );
}

function isDelayedPurchase(value: unknown): value is DelayedPurchase {
  if (!isRecord(value) || !isIsoDate(value.requested_date)) {
    return false;
  }
  if (value.earliest_safe_date === null) {
    return value.delay_days === null && value.impact === null;
  }
  return (
    isIsoDate(value.earliest_safe_date) &&
    isCount(value.delay_days) &&
    isPurchaseImpact(value.impact)
  );
}

function isEmiInstallment(value: unknown): value is EmiInstallment {
  if (!isRecord(value)) {
    return false;
  }
  return (
    isCount(value.number) &&
    value.number >= 1 &&
    isIsoDate(value.due_date) &&
    (INSTALLMENT_WINDOWS as readonly unknown[]).includes(value.window) &&
    isProjectedInr(value.opening_principal_inr) &&
    isProjectedInr(value.principal_inr) &&
    isProjectedInr(value.interest_inr) &&
    isProjectedInr(value.installment_inr) &&
    isProjectedInr(value.gst_inr) &&
    isProjectedInr(value.total_payment_inr) &&
    isProjectedInr(value.closing_principal_inr)
  );
}

function isEmiLoan(value: unknown): value is EmiLoan {
  if (!isRecord(value)) {
    return false;
  }
  return (
    isProjectedInr(value.financed_principal_inr) &&
    isProjectedInr(value.subvention_discount_inr) &&
    isProjectedInr(value.monthly_installment_inr) &&
    isCount(value.installment_count) &&
    isIsoDate(value.first_due_date) &&
    isIsoDate(value.last_due_date) &&
    isProjectedInr(value.total_installments_inr) &&
    isProjectedInr(value.total_interest_inr) &&
    isProjectedInr(value.total_gst_inr) &&
    isProjectedInr(value.total_outlay_inr) &&
    isProjectedInr(value.extra_cost_over_cash_inr) &&
    Array.isArray(value.schedule) &&
    value.schedule.length === value.installment_count &&
    value.schedule.every(isEmiInstallment)
  );
}

function isEmiLiquidity(value: unknown): value is EmiLiquidity {
  return (
    isSimulationOutcome(value) &&
    isRecord(value) &&
    isProjectedInr(value.upfront_outflow_inr) &&
    isCount(value.installments_in_horizon_count) &&
    isCount(value.installments_in_lookahead_count) &&
    isCount(value.installments_beyond_window_count) &&
    isProjectedInr(value.post_emi_sts_inr) &&
    typeof value.causes_shortfall === 'boolean'
  );
}

function isEmiEvaluation(value: unknown): value is EmiEvaluation {
  return (
    isRecord(value) &&
    isEmiTerms(value.terms) &&
    isEmiLoan(value.loan) &&
    isEmiLiquidity(value.liquidity)
  );
}

function isSimulationResponse(value: unknown): value is SimulationResponse {
  if (!isRecord(value)) {
    return false;
  }
  return (
    isNullableString(value.scenario_id) &&
    isUtcTimestamp(value.as_of) &&
    isIsoDate(value.d0) &&
    typeof value.timezone === 'string' &&
    isCount(value.horizon_days) &&
    isIsoDate(value.horizon_end_date) &&
    isIsoDate(value.lookahead_end_date) &&
    isIncomeCertainty(value.income_certainty) &&
    typeof value.includes_estimated_income === 'boolean' &&
    isProjectedInr(value.safety_buffer_inr) &&
    isProjectedInr(value.purchase_amount_inr) &&
    isIsoDate(value.target_date) &&
    isSimulationBaseline(value.baseline) &&
    isPurchaseImpact(value.cash_now) &&
    isDelayedPurchase(value.delayed_purchase) &&
    (value.emi === null || isEmiEvaluation(value.emi))
  );
}

const scenarioPath = (scenarioId: string) =>
  `/simulator/scenarios/${encodeURIComponent(scenarioId)}`;

/** Stateless: compares Cash Now, Delayed Purchase and (with terms) an EMI. Writes nothing. */
export async function evaluatePurchase(
  accessToken: string,
  request: SimulationRequest,
  signal?: AbortSignal,
): Promise<SimulationResponse> {
  const body = await apiRequest('/simulator/evaluate', {
    method: 'POST',
    accessToken,
    body: request,
    ...(signal ? { signal } : {}),
  });
  return requireShape(body, isSimulationResponse, 'Simulation');
}

export async function listScenarios(
  accessToken: string,
  options: { includeArchived?: boolean; signal?: AbortSignal } = {},
): Promise<PurchaseScenario[]> {
  const path = withQuery('/simulator/scenarios', {
    include_archived: options.includeArchived ? true : undefined,
  });
  const body = await apiRequest(path, {
    accessToken,
    ...(options.signal ? { signal: options.signal } : {}),
  });
  return requireList(body, isPurchaseScenario, 'Purchase scenarios');
}

export async function createScenario(
  accessToken: string,
  scenario: ScenarioCreate,
  options: WriteOptions = {},
): Promise<PurchaseScenario> {
  const body = await apiRequest('/simulator/scenarios', {
    method: 'POST',
    accessToken,
    body: scenario,
    idempotencyKey: idempotencyKeyFor(options),
  });
  return requireShape(body, isPurchaseScenario, 'Purchase scenario');
}

/** Re-evaluates a saved scenario against today's ledger (archived ones too). */
export async function evaluateScenario(
  accessToken: string,
  scenarioId: string,
  signal?: AbortSignal,
): Promise<SimulationResponse> {
  const body = await apiRequest(`${scenarioPath(scenarioId)}/evaluate`, {
    method: 'POST',
    accessToken,
    ...(signal ? { signal } : {}),
  });
  return requireShape(body, isSimulationResponse, 'Simulation');
}

/** Idempotent: archiving an archived scenario returns it unchanged. */
export async function archiveScenario(
  accessToken: string,
  scenarioId: string,
): Promise<PurchaseScenario> {
  const body = await apiRequest(`${scenarioPath(scenarioId)}/archive`, {
    method: 'POST',
    accessToken,
  });
  return requireShape(body, isPurchaseScenario, 'Purchase scenario');
}

// --- /api/v1/alerts (Milestone 9: Financial Early Warning Alerts) ---------------------------

export const ALERT_SEVERITIES = ['CRITICAL', 'WARNING', 'INFO'] as const;
export type AlertSeverity = (typeof ALERT_SEVERITIES)[number];
/** Every category, in the server's rank order. */
export const ALERT_CATEGORIES = [
  'SHORTFALL',
  'BUFFER_BREACH',
  'HORIZON_CLIFF',
  'ACCOUNT_SHORTFALL',
  'SAME_DAY_COLLISION',
  'STALE_SNAPSHOT',
  'OVERDUE_BILL',
  'OVERDUE_INCOME',
  'POTENTIAL_DOUBLE_COUNT',
  'BUDGET_PACE',
] as const;
export type AlertCategory = (typeof ALERT_CATEGORIES)[number];
export const EVIDENCE_KINDS = [
  'INR',
  'PERCENT',
  'DATE',
  'MONTH',
  'INT',
  'BOOL',
  'TEXT',
  'ID',
] as const;
export type EvidenceKind = (typeof EVIDENCE_KINDS)[number];

/**
 * One fact behind an alert. `kind` says how to read `value`: INR and PERCENT are two-decimal
 * strings, DATE is YYYY-MM-DD, MONTH is YYYY-MM, INT a number, BOOL a boolean, TEXT and ID
 * strings. Any value may be null (for example the age of a snapshot that does not exist).
 */
export interface AlertEvidence {
  key: string;
  kind: EvidenceKind;
  value: string | number | boolean | null;
}

export interface FinancialAlert {
  alert_key: string;
  category: AlertCategory;
  severity: AlertSeverity;
  title: string;
  explanation: string;
  action_hint: string;
  relevant_date: string | null;
  amount_inr: string | null;
  evidence: AlertEvidence[];
}

export interface AlertsSummary {
  total_count: number;
  critical_count: number;
  warning_count: number;
  info_count: number;
  by_category: Record<AlertCategory, number>;
}

/** `summary` counts every alert; the severity/category filters only narrow `alerts`. */
export interface AlertsResponse {
  as_of: string;
  d0: string;
  timezone: string;
  horizon_days: number;
  horizon_end_date: string;
  income_certainty: IncomeCertainty;
  includes_estimated_income: boolean;
  safety_buffer_inr: string;
  severity_filter: AlertSeverity | null;
  category_filter: AlertCategory | null;
  summary: AlertsSummary;
  filtered_count: number;
  alerts: FinancialAlert[];
}

export interface AlertsQuery {
  horizonDays?: number;
  incomeCertainty?: IncomeCertainty;
  severity?: AlertSeverity;
  category?: AlertCategory;
}

const MONTH_STRING = /^\d{4}-\d{2}$/;
const UUID_STRING = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

const isAlertSeverity = (value: unknown): value is AlertSeverity =>
  (ALERT_SEVERITIES as readonly unknown[]).includes(value);

const isAlertCategory = (value: unknown): value is AlertCategory =>
  (ALERT_CATEGORIES as readonly unknown[]).includes(value);

function isEvidenceValue(kind: EvidenceKind, value: unknown): boolean {
  if (value === null) {
    return true;
  }
  switch (kind) {
    case 'INR':
    case 'PERCENT':
      return isProjectedInr(value);
    case 'DATE':
      return isIsoDate(value);
    case 'MONTH':
      return typeof value === 'string' && MONTH_STRING.test(value);
    case 'INT':
      return typeof value === 'number' && Number.isInteger(value);
    case 'BOOL':
      return typeof value === 'boolean';
    case 'ID':
      return typeof value === 'string' && UUID_STRING.test(value);
    case 'TEXT':
      return typeof value === 'string';
  }
}

function isAlertEvidence(value: unknown): value is AlertEvidence {
  if (!isRecord(value) || typeof value.key !== 'string') {
    return false;
  }
  const kind = value.kind;
  return (
    (EVIDENCE_KINDS as readonly unknown[]).includes(kind) &&
    isEvidenceValue(kind as EvidenceKind, value.value)
  );
}

function isFinancialAlert(value: unknown): value is FinancialAlert {
  if (!isRecord(value)) {
    return false;
  }
  return (
    typeof value.alert_key === 'string' &&
    isAlertCategory(value.category) &&
    isAlertSeverity(value.severity) &&
    typeof value.title === 'string' &&
    typeof value.explanation === 'string' &&
    typeof value.action_hint === 'string' &&
    (value.relevant_date === null || isIsoDate(value.relevant_date)) &&
    (value.amount_inr === null || isProjectedInr(value.amount_inr)) &&
    Array.isArray(value.evidence) &&
    value.evidence.every(isAlertEvidence)
  );
}

function isAlertsSummary(value: unknown): value is AlertsSummary {
  if (!isRecord(value) || !isRecord(value.by_category)) {
    return false;
  }
  const byCategory = value.by_category;
  return (
    isCount(value.total_count) &&
    isCount(value.critical_count) &&
    isCount(value.warning_count) &&
    isCount(value.info_count) &&
    ALERT_CATEGORIES.every((category) => isCount(byCategory[category]))
  );
}

function isAlertsResponse(value: unknown): value is AlertsResponse {
  if (!isRecord(value)) {
    return false;
  }
  return (
    isUtcTimestamp(value.as_of) &&
    isIsoDate(value.d0) &&
    typeof value.timezone === 'string' &&
    isCount(value.horizon_days) &&
    isIsoDate(value.horizon_end_date) &&
    isIncomeCertainty(value.income_certainty) &&
    typeof value.includes_estimated_income === 'boolean' &&
    isProjectedInr(value.safety_buffer_inr) &&
    (value.severity_filter === null || isAlertSeverity(value.severity_filter)) &&
    (value.category_filter === null || isAlertCategory(value.category_filter)) &&
    isAlertsSummary(value.summary) &&
    Array.isArray(value.alerts) &&
    value.alerts.every(isFinancialAlert) &&
    value.filtered_count === value.alerts.length
  );
}

export async function fetchAlerts(
  accessToken: string,
  query: AlertsQuery = {},
  signal?: AbortSignal,
): Promise<AlertsResponse> {
  const path = withQuery('/alerts', {
    horizon_days: query.horizonDays,
    income_certainty: query.incomeCertainty,
    severity: query.severity,
    category: query.category,
  });
  const body = await apiRequest(path, { accessToken, ...(signal ? { signal } : {}) });
  return requireShape(body, isAlertsResponse, 'Alerts');
}

// --- /api/v1/audit-events (Milestone 10) --------------------------------------------------

export const AUDIT_EVENT_TYPES = [
  'transaction.created',
  'transaction.voided',
  'transfer.created',
  'transfer.voided',
  'snapshot.created',
  'csv_import.committed',
  'occurrence.settled_with_txn',
  'occurrence.settled_manual',
  'occurrence.skipped',
  'savings_goal.created',
  'savings_goal.archived',
  'savings_allocation.created',
  'purchase_scenario.created',
  'purchase_scenario.archived',
] as const;
export type AuditEventType = (typeof AUDIT_EVENT_TYPES)[number];

export const AUDIT_ENTITY_TYPES = [
  'balance_snapshot',
  'csv_import_batch',
  'purchase_scenario',
  'savings_allocation',
  'savings_goal',
  'scheduled_occurrence',
  'transaction',
  'transfer',
] as const;
export type AuditEntityType = (typeof AUDIT_ENTITY_TYPES)[number];

/** Sanitized facts only: ids, dates, two-decimal amounts, counts, flags and status codes. */
export type AuditMetadataValue = string | number | boolean | null;

export interface AuditEvent {
  id: string;
  event_type: string;
  entity_type: string;
  entity_id: string | null;
  request_id: string | null;
  idempotency_key: string | null;
  metadata: Record<string, AuditMetadataValue>;
  /** UTC, `...Z`. */
  created_at: string;
}

export interface AuditEventsPage {
  items: AuditEvent[];
  total_count: number;
  limit: number;
  offset: number;
}

export interface AuditEventsQuery {
  eventType?: AuditEventType;
  entityType?: AuditEntityType;
  /** 1..100, server default 50. */
  limit?: number;
  /** >= 0, server default 0. */
  offset?: number;
}

function isAuditMetadataValue(value: unknown): value is AuditMetadataValue {
  return (
    value === null ||
    typeof value === 'string' ||
    typeof value === 'boolean' ||
    (typeof value === 'number' && Number.isInteger(value))
  );
}

function isAuditEvent(value: unknown): value is AuditEvent {
  if (!isRecord(value) || !isRecord(value.metadata) || Array.isArray(value.metadata)) {
    return false;
  }
  return (
    typeof value.id === 'string' &&
    typeof value.event_type === 'string' &&
    value.event_type.length > 0 &&
    typeof value.entity_type === 'string' &&
    value.entity_type.length > 0 &&
    isNullableString(value.entity_id) &&
    isNullableString(value.request_id) &&
    isNullableString(value.idempotency_key) &&
    Object.values(value.metadata).every(isAuditMetadataValue) &&
    isUtcTimestamp(value.created_at)
  );
}

function isAuditEventsPage(value: unknown): value is AuditEventsPage {
  if (!isRecord(value) || !Array.isArray(value.items)) {
    return false;
  }
  return (
    value.items.every(isAuditEvent) &&
    isCount(value.total_count) &&
    isCount(value.limit) &&
    isCount(value.offset) &&
    value.items.length <= value.limit
  );
}

/** Newest first (`created_at DESC, id DESC`); read-only. */
export async function fetchAuditEvents(
  accessToken: string,
  query: AuditEventsQuery = {},
  signal?: AbortSignal,
): Promise<AuditEventsPage> {
  const path = withQuery('/audit-events', {
    event_type: query.eventType,
    entity_type: query.entityType,
    limit: query.limit,
    offset: query.offset,
  });
  const body = await apiRequest(path, { accessToken, ...(signal ? { signal } : {}) });
  return requireShape(body, isAuditEventsPage, 'Audit events');
}

// ---------------------------------------------------------------------------
// Account deletion (Milestone 11; ADR-0009)
// ---------------------------------------------------------------------------

export const DELETION_STATUSES = [
  'PENDING_AUTH_DELETION',
  'AUTH_DELETED',
  'FAILED',
  'COMPLETED',
] as const;
export type DeletionStatus = (typeof DELETION_STATUSES)[number];
export type DeletionFailureStage = 'AUTH_DELETE' | 'DB_PURGE';
export const DELETION_CONFIRM_PHRASE = 'DELETE';
export const DELETION_ALREADY_REQUESTED = 'DELETION_ALREADY_REQUESTED';

/** The caller's latest deletion request; internal fields (errors, leases) are never sent. */
export interface DeletionRequest {
  id: string;
  status: DeletionStatus;
  requested_at: string;
  auth_deleted_at: string | null;
  completed_at: string | null;
  failed_at: string | null;
  failure_stage: DeletionFailureStage | null;
  attempt_count: number;
}

const isNullableUtcTimestamp = (value: unknown): value is string | null =>
  value === null || isUtcTimestamp(value);

function isDeletionRequest(value: unknown): value is DeletionRequest {
  if (!isRecord(value)) {
    return false;
  }
  return (
    typeof value.id === 'string' &&
    value.id.length > 0 &&
    typeof value.status === 'string' &&
    (DELETION_STATUSES as readonly string[]).includes(value.status) &&
    isUtcTimestamp(value.requested_at) &&
    isNullableUtcTimestamp(value.auth_deleted_at) &&
    isNullableUtcTimestamp(value.completed_at) &&
    isNullableUtcTimestamp(value.failed_at) &&
    (value.failure_stage === null ||
      value.failure_stage === 'AUTH_DELETE' ||
      value.failure_stage === 'DB_PURGE') &&
    isCount(value.attempt_count)
  );
}

interface DeletionStatusResponse {
  deletion_request: DeletionRequest | null;
}

function isDeletionStatusResponse(value: unknown): value is DeletionStatusResponse {
  return (
    isRecord(value) &&
    'deletion_request' in value &&
    (value.deletion_request === null || isDeletionRequest(value.deletion_request))
  );
}

/**
 * POST /me/deletion: request permanent deletion (202). Works only once per account:
 * 409 DELETION_ALREADY_REQUESTED afterwards. Every other route then answers
 * 403 ACCOUNT_DELETION_IN_PROGRESS; only `fetchDeletionStatus` keeps working.
 */
export async function requestAccountDeletion(accessToken: string): Promise<DeletionRequest> {
  const body = await apiRequest('/me/deletion', {
    method: 'POST',
    accessToken,
    body: { confirm_phrase: DELETION_CONFIRM_PHRASE },
  });
  const parsed = requireShape(body, isDeletionStatusResponse, 'Account deletion');
  if (parsed.deletion_request === null) {
    throw new ApiError(
      200,
      'INVALID_RESPONSE',
      'Account deletion response had an unexpected shape.',
      null,
    );
  }
  return parsed.deletion_request;
}

/** GET /me/deletion: the latest request, or `null` when deletion was never requested. */
export async function fetchDeletionStatus(
  accessToken: string,
  signal?: AbortSignal,
): Promise<DeletionRequest | null> {
  const body = await apiRequest('/me/deletion', { accessToken, ...(signal ? { signal } : {}) });
  return requireShape(body, isDeletionStatusResponse, 'Account deletion status').deletion_request;
}
