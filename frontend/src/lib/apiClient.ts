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
