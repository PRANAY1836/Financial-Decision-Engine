import type {
  Account,
  BalanceSnapshot,
  Budget,
  Category,
  MatchCandidate,
  Occurrence,
  RecurringRule,
  RecurringRuleWriteResult,
  SnapshotTransactionDecision,
  Transaction,
  Transfer,
} from '../lib/apiClient.ts';

export type FetchFn = (url: string, init: RequestInit) => Promise<Response>;

export function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

export function envelope(code: string, message: string, requestId = 'req-0001') {
  return { error: { code, message, details: null, request_id: requestId } };
}

export function snapshot(overrides: Partial<BalanceSnapshot> = {}): BalanceSnapshot {
  return {
    id: 'snap-1',
    account_id: 'acc-1',
    balance_inr: '125000.50',
    balance_basis: 'AVAILABLE',
    boundary_mode: 'END_OF_DAY',
    cutoff_rank: 3,
    snapshot_date: '2026-12-12',
    snapshot_time_at: null,
    snapshot_timezone: 'Asia/Kolkata',
    normalized_effective_at: '2026-12-12T18:29:59.999999Z',
    note: null,
    created_at: '2026-12-13T09:00:00Z',
    ...overrides,
  };
}

export function account(overrides: Partial<Account> = {}): Account {
  return {
    id: 'acc-1',
    name: 'HDFC Savings',
    account_type: 'BANK_SAVINGS',
    currency_code: 'INR',
    is_archived: false,
    created_at: '2026-12-01T09:00:00Z',
    updated_at: '2026-12-01T09:00:00Z',
    latest_snapshot: snapshot(),
    freshness_status: 'FRESH',
    snapshot_age_days: 1,
    ...overrides,
  };
}

export function category(overrides: Partial<Category> = {}): Category {
  return {
    id: 'cat-1',
    name: 'Groceries',
    kind: 'EXPENSE',
    is_system: true,
    is_archived: false,
    created_at: '2026-12-01T09:00:00Z',
    updated_at: '2026-12-01T09:00:00Z',
    ...overrides,
  };
}

/** The JSON body a mocked fetch call sent (undefined when it sent none). */
export function sentJson(init: RequestInit | undefined): unknown {
  return typeof init?.body === 'string' ? (JSON.parse(init.body) as unknown) : undefined;
}

export function transaction(overrides: Partial<Transaction> = {}): Transaction {
  return {
    id: 'txn-1',
    account_id: 'acc-1',
    category_id: 'cat-1',
    transfer_id: null,
    txn_type: 'EXPENSE',
    direction: 'DEBIT',
    amount_inr: '1250.50',
    txn_date: '2026-12-10',
    txn_time_at: null,
    merchant_or_title: 'Big Basket',
    note: null,
    status: 'POSTED',
    voided_at: null,
    void_reason: null,
    created_at: '2026-12-10T09:00:00Z',
    updated_at: '2026-12-10T09:00:00Z',
    ...overrides,
  };
}

export function transfer(overrides: Partial<Transfer> = {}): Transfer {
  return {
    id: 'trf-1',
    from_account_id: 'acc-1',
    to_account_id: 'acc-2',
    amount_inr: '5000.00',
    transfer_date: '2026-12-11',
    transfer_time_at: null,
    note: null,
    status: 'POSTED',
    voided_at: null,
    out_transaction_id: 'leg-out',
    in_transaction_id: 'leg-in',
    created_at: '2026-12-11T09:00:00Z',
    updated_at: '2026-12-11T09:00:00Z',
    ...overrides,
  };
}

export function decision(
  overrides: Partial<SnapshotTransactionDecision> = {},
): SnapshotTransactionDecision {
  return {
    id: 'dec-1',
    account_id: 'acc-1',
    snapshot_id: 'snap-1',
    transaction_id: 'txn-1',
    decision: 'INCLUDED_IN_SNAPSHOT',
    reason: null,
    created_at: '2026-12-12T09:00:00Z',
    updated_at: '2026-12-12T09:00:00Z',
    ...overrides,
  };
}

export function budget(overrides: Partial<Budget> = {}): Budget {
  return {
    id: 'bud-1',
    category_id: 'cat-1',
    category_name: 'Groceries',
    month: '2026-12',
    month_start: '2026-12-01',
    limit_inr: '12000.00',
    spent_inr: '3000.50',
    remaining_inr: '8999.50',
    utilization_pct: '25.00',
    is_over_budget: false,
    created_at: '2026-12-01T09:00:00Z',
    updated_at: '2026-12-01T09:00:00Z',
    ...overrides,
  };
}

export function recurringRule(overrides: Partial<RecurringRule> = {}): RecurringRule {
  return {
    id: 'rule-1',
    account_id: 'acc-1',
    category_id: null,
    title: 'Rent',
    rule_type: 'EXPENSE',
    amount_inr: '25000.00',
    certainty: null,
    cadence: 'MONTHLY',
    anchor_date: '2026-01-31',
    end_date: null,
    is_active: true,
    note: null,
    created_at: '2026-12-01T09:00:00Z',
    updated_at: '2026-12-01T09:00:00Z',
    ...overrides,
  };
}

export function ruleWrite(
  overrides: Partial<RecurringRuleWriteResult> = {},
): RecurringRuleWriteResult {
  return {
    ...recurringRule(),
    materialized: { created: 13, updated: 0, skipped: 0 },
    ...overrides,
  };
}

export function occurrence(overrides: Partial<Occurrence> = {}): Occurrence {
  return {
    id: 'occ-1',
    rule_id: 'rule-1',
    account_id: 'acc-1',
    category_id: null,
    title: 'Rent',
    occurrence_type: 'EXPENSE',
    expected_date: '2026-12-31',
    expected_amount_inr: '25000.00',
    certainty: null,
    status: 'PENDING',
    matched_transaction_id: null,
    settled_date: null,
    settled_amount_inr: null,
    settlement_timezone: null,
    settled_at: null,
    settlement_note: null,
    is_overdue: false,
    created_at: '2026-12-01T09:00:00Z',
    updated_at: '2026-12-01T09:00:00Z',
    ...overrides,
  };
}

export function matchCandidate(overrides: Partial<MatchCandidate> = {}): MatchCandidate {
  return {
    transaction: transaction({ id: 'txn-9', merchant_or_title: 'Rent December', amount_inr: '25000.00' }),
    score: 100,
    band: 'HIGH',
    breakdown: { amount: 45, date: 30, account: 15, category_title: 10 },
    date_distance_days: 0,
    amount_difference_inr: '0.00',
    ...overrides,
  };
}
