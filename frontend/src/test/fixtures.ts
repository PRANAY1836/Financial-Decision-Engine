import type {
  AuditEvent,
  DeletionRequest,
  AuditEventsPage,
  Account,
  AlertCategory,
  AlertsResponse,
  AlertsSummary,
  BalanceSnapshot,
  Budget,
  Category,
  EmiEvaluation,
  EmiInstallment,
  EmiTerms,
  FinancialAlert,
  ImportBatch,
  ImportBatchDetail,
  ImportRow,
  MatchCandidate,
  Occurrence,
  PurchaseScenario,
  RecurringRule,
  RecurringRuleWriteResult,
  SavingsAllocation,
  SavingsGoal,
  SimulatedPoint,
  SimulationOutcome,
  SimulationResponse,
  SimulationStatus,
  SnapshotTransactionDecision,
  StsCurvePoint,
  StsResponse,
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
    import_batch_id: null,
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

export function savingsGoal(overrides: Partial<SavingsGoal> = {}): SavingsGoal {
  return {
    id: 'goal-1',
    name: 'Emergency fund',
    target_amount_inr: '100000.00',
    target_date: '2027-03-31',
    dedicated_account_id: 'acc-1',
    is_archived: false,
    note: null,
    planned_total_inr: '15000.00',
    completed_total_inr: '10000.00',
    earmarked_total_inr: '25000.00',
    progress_pct: '25.00',
    created_at: '2026-12-01T09:00:00Z',
    updated_at: '2026-12-01T09:00:00Z',
    ...overrides,
  };
}

export function allocation(overrides: Partial<SavingsAllocation> = {}): SavingsAllocation {
  return {
    id: 'alloc-1',
    goal_id: 'goal-1',
    source_account_id: 'acc-1',
    allocation_mode: 'EARMARK',
    allocation_date: '2026-12-20',
    amount_inr: '10000.00',
    status: 'PLANNED',
    note: null,
    created_at: '2026-12-01T09:00:00Z',
    updated_at: '2026-12-01T09:00:00Z',
    ...overrides,
  };
}

export function importRow(overrides: Partial<ImportRow> = {}): ImportRow {
  return {
    id: 'row-1',
    row_number: 1,
    row_fingerprint: 'a'.repeat(64),
    status: 'VALID',
    parsed_txn_date: '2026-12-01',
    parsed_txn_type: 'EXPENSE',
    parsed_amount_inr: '1250.50',
    parsed_merchant_or_title: 'UPI/Swiggy',
    parsed_category_id: null,
    error_message: null,
    created_transaction_id: null,
    ...overrides,
  };
}

export function importBatch(overrides: Partial<ImportBatchDetail> = {}): ImportBatchDetail {
  return {
    id: 'batch-1',
    account_id: 'acc-1',
    filename: 'december.csv',
    file_sha256: 'b'.repeat(64),
    status: 'PREVIEWED',
    total_rows: 4,
    valid_rows: 2,
    duplicate_rows: 1,
    error_rows: 1,
    imported_rows: 0,
    committed_at: null,
    created_at: '2026-12-15T06:00:00Z',
    updated_at: '2026-12-15T06:00:00Z',
    rows: [
      importRow(),
      importRow({
        id: 'row-2',
        row_number: 2,
        row_fingerprint: 'c'.repeat(64),
        parsed_txn_type: 'INCOME',
        parsed_amount_inr: '125000.00',
        parsed_merchant_or_title: 'NEFT Salary',
      }),
      importRow({
        id: 'row-3',
        row_number: 3,
        row_fingerprint: 'd'.repeat(64),
        status: 'DUPLICATE',
        parsed_merchant_or_title: 'Chai',
        parsed_amount_inr: '20.00',
        error_message: 'Matches an existing transaction on this account.',
      }),
      importRow({
        id: 'row-4',
        row_number: 4,
        row_fingerprint: 'e'.repeat(64),
        status: 'ERROR',
        parsed_txn_date: null,
        parsed_txn_type: null,
        parsed_amount_inr: null,
        parsed_merchant_or_title: null,
        error_message: "Date '31/02/2026' is not a real calendar date.",
      }),
    ],
    ...overrides,
  };
}

/** The list-endpoint shape of ``importBatch``: the same batch without its rows. */
export function importBatchSummary(overrides: Partial<ImportBatch> = {}): ImportBatch {
  const detail: Partial<ImportBatchDetail> = importBatch(overrides);
  delete detail.rows;
  return detail as ImportBatch;
}

/** One curve point; trough and closing default to the opening (no flows). */
export function stsPoint(date: string, liquid: string, overrides: Partial<StsCurvePoint> = {}) {
  return {
    date,
    opening_liquid_inr: liquid,
    outflows_inr: '0.00',
    inflows_inr: '0.00',
    trough_liquid_inr: liquid,
    closing_liquid_inr: liquid,
    earmarked_cumulative_inr: '0.00',
    trough_unencumbered_inr: liquid,
    closing_unencumbered_inr: liquid,
    same_day_collision: false,
    ...overrides,
  } satisfies StsCurvePoint;
}

function isoDay(offset: number): string {
  const day = new Date(Date.UTC(2026, 2, 15 + offset));
  return day.toISOString().slice(0, 10);
}

/**
 * d0 = 2026-03-15, horizon 7 days: 48,400 liquid; rent of 20,000 on 20 Mar and a
 * 5,000 earmark from 16 Mar, so U bottoms out at 23,400 on 20 Mar.
 */
export function stsResponse(overrides: Partial<StsResponse> = {}): StsResponse {
  const daily = Array.from({ length: 8 }, (_, offset) => {
    const afterRent = offset >= 5;
    const liquid = afterRent ? '28400.00' : '48400.00';
    const earmarked = offset >= 1 ? '5000.00' : '0.00';
    const unencumbered = afterRent ? '23400.00' : offset >= 1 ? '43400.00' : '48400.00';
    return stsPoint(isoDay(offset), liquid, {
      ...(offset === 5
        ? { opening_liquid_inr: '48400.00', outflows_inr: '20000.00' }
        : {}),
      earmarked_cumulative_inr: earmarked,
      trough_unencumbered_inr: unencumbered,
      closing_unencumbered_inr: unencumbered,
    });
  });
  const lookahead = Array.from({ length: 7 }, (_, index) =>
    stsPoint(isoDay(8 + index), '28400.00', {
      earmarked_cumulative_inr: '5000.00',
      trough_unencumbered_inr: '23400.00',
      closing_unencumbered_inr: '23400.00',
    }),
  );
  return {
    as_of: '2026-03-15T06:00:00Z',
    d0: '2026-03-15',
    timezone: 'Asia/Kolkata',
    horizon_days: 7,
    income_certainty: 'CONFIRMED_ONLY',
    includes_estimated_income: false,
    safety_buffer_inr: '1000.00',
    safe_to_spend_inr: '22400.00',
    current_liquid_balance_inr: '48400.00',
    current_unencumbered_balance_inr: '48400.00',
    total_earmarked_inr: '0.00',
    earmarked_through_horizon_inr: '5000.00',
    min_liquid_balance_inr: '28400.00',
    min_liquid_balance_date: '2026-03-20',
    min_unencumbered_balance_inr: '23400.00',
    binding_trough_date: '2026-03-20',
    binding_drivers: [
      {
        kind: 'SCHEDULED_EXPENSE',
        source_id: 'occ-rent',
        account_id: 'acc-1',
        title: 'Rent',
        date: '2026-03-20',
        amount_inr: '20000.00',
        is_overdue: false,
      },
      {
        kind: 'EARMARK',
        source_id: 'alloc-trip',
        account_id: null,
        title: 'Trip',
        date: '2026-03-16',
        amount_inr: '5000.00',
        is_overdue: false,
      },
    ],
    horizon_cliff: {
      triggered: false,
      lookahead_days: 7,
      lookahead_start_date: '2026-03-23',
      lookahead_end_date: '2026-03-29',
      lookahead_min_unencumbered_inr: '23400.00',
      cliff_date: null,
      projected_unencumbered_after_sts_inr: '1000.00',
      cliff_safe_sts_inr: '22400.00',
    },
    account_summaries: [
      {
        account_id: 'acc-1',
        name: 'HDFC Savings',
        account_type: 'BANK_SAVINGS',
        current_liquid_balance_inr: '43800.00',
        freshness_status: 'FRESH',
        snapshot_age_days: 4,
        missing_snapshot: false,
        anchor_snapshot_id: 'snap-1',
        min_projected_liquid_balance_inr: '23800.00',
        min_balance_date: '2026-03-20',
        has_account_shortfall: false,
        ambiguous_same_day_txn_ids: [],
      },
      {
        account_id: 'acc-2',
        name: 'Cash',
        account_type: 'CASH',
        current_liquid_balance_inr: '4600.00',
        freshness_status: 'MISSING',
        snapshot_age_days: null,
        missing_snapshot: true,
        anchor_snapshot_id: null,
        min_projected_liquid_balance_inr: '4600.00',
        min_balance_date: '2026-03-15',
        has_account_shortfall: false,
        ambiguous_same_day_txn_ids: [],
      },
    ],
    warnings_summary: {
      missing_snapshot_count: 1,
      stale_warning_count: 0,
      stale_critical_count: 0,
      overdue_expense_count: 0,
      severely_overdue_expense_count: 0,
      overdue_income_count: 0,
      same_day_collision_count: 0,
      ambiguous_same_day_txn_count: 0,
      account_shortfall_count: 0,
    },
    daily_curve: daily,
    lookahead_curve: lookahead,
    ...overrides,
  };
}

// --- Milestone 8: Purchase Impact Simulator ------------------------------------------------

export function simPoint(date: string, liquid: string, unencumbered: string): SimulatedPoint {
  return {
    date,
    trough_liquid_inr: liquid,
    trough_unencumbered_inr: unencumbered,
    same_day_collision: false,
  };
}

/** [first day offset, L, U] steps, held until the next step: 8 horizon days + 7 lookahead days. */
type Step = readonly [number, string, string];

function stepCurves(steps: readonly Step[]) {
  const at = (offset: number) => {
    let current: Step = steps[0] ?? [0, '0.00', '0.00'];
    for (const step of steps) {
      if (step[0] <= offset) {
        current = step;
      }
    }
    return simPoint(isoDay(offset), current[1], current[2]);
  };
  return {
    daily_curve: Array.from({ length: 8 }, (_, offset) => at(offset)),
    lookahead_curve: Array.from({ length: 7 }, (_, index) => at(8 + index)),
  };
}

/** Every plan in these fixtures bottoms out on 20 Mar (rent) and keeps exactly the buffer. */
function simOutcome(
  steps: readonly Step[],
  minLiquid: string,
  minUnencumbered: string,
  stsAfter: string,
  status: SimulationStatus = 'SAFE',
): SimulationOutcome {
  return {
    min_liquid_balance_inr: minLiquid,
    min_liquid_balance_date: '2026-03-20',
    min_unencumbered_balance_inr: minUnencumbered,
    binding_trough_date: '2026-03-20',
    breaches_buffer: false,
    horizon_cliff: {
      triggered: false,
      lookahead_days: 7,
      lookahead_start_date: '2026-03-23',
      lookahead_end_date: '2026-03-29',
      lookahead_min_unencumbered_inr: minUnencumbered,
      cliff_date: null,
      projected_unencumbered_after_sts_inr: '10000.00',
      cliff_safe_sts_inr: stsAfter,
    },
    status,
    ...stepCurves(steps),
  };
}

export const EMI_TERMS: EmiTerms = {
  mode: 'REDUCING_BALANCE',
  tenure_months: 6,
  annual_interest_rate_pct: '15.000',
  down_payment_inr: '0.00',
  processing_fee_inr: '500.00',
  apply_gst_on_interest: false,
};

export function purchaseScenario(overrides: Partial<PurchaseScenario> = {}): PurchaseScenario {
  return {
    id: 'scn-1',
    title: 'Laptop',
    purchase_amount_inr: '60000.00',
    target_date: '2026-03-17',
    horizon_days: 7,
    income_certainty: 'CONFIRMED_ONLY',
    emi: null,
    notes: null,
    is_archived: false,
    created_at: '2026-03-15T06:00:00Z',
    updated_at: '2026-03-15T06:00:00Z',
    ...overrides,
  };
}

/** The frozen ADR-0010 vector: Rs 60,000 at 15% over 6 months, Rs 500 fee, bought 17 Mar. */
const REDUCING_SCHEDULE: readonly (readonly [string, string, string, string, string, string])[] = [
  ['2026-04-17', '60000.00', '9692.03', '750.00', '10442.03', '50307.97'],
  ['2026-05-17', '50307.97', '9813.18', '628.85', '10442.03', '40494.79'],
  ['2026-06-17', '40494.79', '9935.85', '506.18', '10442.03', '30558.94'],
  ['2026-07-17', '30558.94', '10060.04', '381.99', '10442.03', '20498.90'],
  ['2026-08-17', '20498.90', '10185.79', '256.24', '10442.03', '10313.11'],
  ['2026-09-17', '10313.11', '10313.11', '128.91', '10442.02', '0.00'],
];

/** All six instalments fall after the 7-day lookahead (29 Mar): only the fee is overlaid. */
export function emiEvaluation(overrides: Partial<EmiEvaluation> = {}): EmiEvaluation {
  const schedule = REDUCING_SCHEDULE.map(
    ([due, opening, principal, interest, installment, closing], index): EmiInstallment => ({
      number: index + 1,
      due_date: due,
      window: 'BEYOND',
      opening_principal_inr: opening,
      principal_inr: principal,
      interest_inr: interest,
      installment_inr: installment,
      gst_inr: '0.00',
      total_payment_inr: installment,
      closing_principal_inr: closing,
    }),
  );
  return {
    terms: EMI_TERMS,
    loan: {
      financed_principal_inr: '60000.00',
      subvention_discount_inr: '0.00',
      monthly_installment_inr: '10442.03',
      installment_count: 6,
      first_due_date: '2026-04-17',
      last_due_date: '2026-09-17',
      total_installments_inr: '62652.17',
      total_interest_inr: '2652.17',
      total_gst_inr: '0.00',
      total_outlay_inr: '63152.17',
      extra_cost_over_cash_inr: '3152.17',
      schedule,
    },
    liquidity: {
      ...simOutcome(
        [
          [0, '100000.00', '95000.00'],
          [2, '99500.00', '94500.00'],
          [5, '79500.00', '74500.00'],
        ],
        '79500.00',
        '74500.00',
        '64500.00',
      ),
      upfront_outflow_inr: '500.00',
      installments_in_horizon_count: 0,
      installments_in_lookahead_count: 0,
      installments_beyond_window_count: 6,
      post_emi_sts_inr: '64500.00',
      causes_shortfall: false,
    },
    ...overrides,
  };
}

/**
 * d0 = 2026-03-15, horizon 7 days, buffer 10,000: 1,00,000 liquid with a 5,000 earmark and
 * rent of 20,000 on 20 Mar (baseline STS 65,000). Buying for 60,000 on 17 Mar leaves U at
 * 15,000 from 20 Mar (STS 5,000): safe, so the delayed plan is the same day.
 */
export function simulationResponse(
  overrides: Partial<SimulationResponse> = {},
): SimulationResponse {
  const cashNow = {
    ...simOutcome(
      [
        [0, '100000.00', '95000.00'],
        [2, '40000.00', '35000.00'],
        [5, '20000.00', '15000.00'],
      ],
      '20000.00',
      '15000.00',
      '5000.00',
    ),
    purchase_date: '2026-03-17',
    post_purchase_sts_inr: '5000.00',
    causes_shortfall: false,
  };
  return {
    scenario_id: null,
    as_of: '2026-03-15T06:00:00Z',
    d0: '2026-03-15',
    timezone: 'Asia/Kolkata',
    horizon_days: 7,
    horizon_end_date: '2026-03-22',
    lookahead_end_date: '2026-03-29',
    income_certainty: 'CONFIRMED_ONLY',
    includes_estimated_income: false,
    safety_buffer_inr: '10000.00',
    purchase_amount_inr: '60000.00',
    target_date: '2026-03-17',
    baseline: {
      ...simOutcome(
        [
          [0, '100000.00', '95000.00'],
          [5, '80000.00', '75000.00'],
        ],
        '80000.00',
        '75000.00',
        '65000.00',
      ),
      safe_to_spend_inr: '65000.00',
      has_shortfall: false,
    },
    cash_now: cashNow,
    delayed_purchase: {
      requested_date: '2026-03-17',
      earliest_safe_date: '2026-03-17',
      delay_days: 0,
      impact: cashNow,
    },
    emi: null,
    ...overrides,
  };
}

// --- Milestone 9: alerts ---------------------------------------------------------------------

const ALERT_CATEGORY_ORDER: AlertCategory[] = [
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
];

export const SHORTFALL_ALERT: FinancialAlert = {
  alert_key: 'SHORTFALL:aggregate',
  category: 'SHORTFALL',
  severity: 'CRITICAL',
  title: 'Cash shortfall projected',
  explanation:
    'Liquid cash across your active accounts is projected to fall to -₹4,900.00 on 17 Mar ' +
    '2026, within the next 30 days. Unencumbered cash bottoms out at -₹4,900.00 against your ' +
    '₹1,000.00 safety buffer.',
  action_hint:
    'Open the Overview tab to see the outflows that hold the balance down, and check that ' +
    'each one is still due and that every account balance is current.',
  relevant_date: '2026-03-17',
  amount_inr: '4900.00',
  evidence: [
    { key: 'min_liquid_balance_inr', kind: 'INR', value: '-4900.00' },
    { key: 'min_liquid_date', kind: 'DATE', value: '2026-03-17' },
    { key: 'shortfall_inr', kind: 'INR', value: '4900.00' },
    { key: 'min_unencumbered_balance_inr', kind: 'INR', value: '-4900.00' },
    { key: 'binding_trough_date', kind: 'DATE', value: '2026-03-17' },
    { key: 'safety_buffer_inr', kind: 'INR', value: '1000.00' },
    { key: 'binding_driver_1_title', kind: 'TEXT', value: 'Insurance' },
    { key: 'binding_driver_1_amount_inr', kind: 'INR', value: '25000.00' },
  ],
};

export const BUDGET_ALERT: FinancialAlert = {
  alert_key: 'BUDGET_PACE:7b0f3c2e-2c55-4f7c-9d61-3a1e5f0b9a10',
  category: 'BUDGET_PACE',
  severity: 'WARNING',
  title: 'Travel spending ahead of pace',
  explanation:
    'You have spent ₹1,000.00 of your ₹2,000.00 Travel budget for March 2026 (50.00%) as of ' +
    'day 15 of 31. At this pace the month would end at ₹2,066.67, above the limit.',
  action_hint:
    "Review this month's Travel transactions in the Transactions tab and the limit in the " +
    'Budgets tab.',
  relevant_date: null,
  amount_inr: '1000.00',
  evidence: [
    { key: 'budget_id', kind: 'ID', value: '7b0f3c2e-2c55-4f7c-9d61-3a1e5f0b9a10' },
    { key: 'category_id', kind: 'ID', value: '0c4a3b1d-8e2f-4a6b-9c7d-5e1f2a3b4c5d' },
    { key: 'category_name', kind: 'TEXT', value: 'Travel' },
    { key: 'month', kind: 'MONTH', value: '2026-03' },
    { key: 'limit_inr', kind: 'INR', value: '2000.00' },
    { key: 'spent_inr', kind: 'INR', value: '1000.00' },
    { key: 'remaining_inr', kind: 'INR', value: '1000.00' },
    { key: 'spent_pct', kind: 'PERCENT', value: '50.00' },
    { key: 'projected_month_end_inr', kind: 'INR', value: '2066.67' },
    { key: 'day_of_month', kind: 'INT', value: 15 },
    { key: 'days_in_month', kind: 'INT', value: 31 },
  ],
};

export const OVERDUE_INCOME_ALERT: FinancialAlert = {
  alert_key: 'OVERDUE_INCOME:5d2e8f1a-3b4c-4d5e-8f6a-7b8c9d0e1f2a',
  category: 'OVERDUE_INCOME',
  severity: 'INFO',
  title: 'Income not received: Freelance',
  explanation:
    'Freelance for ₹3,000.00 was expected on 5 Mar 2026 and is 10 days overdue. It is left ' +
    'out of the projection until it is posted or settled.',
  action_hint:
    'If it arrived, match its transaction or mark it settled manually under Upcoming & ' +
    'overdue in the Recurring tab; if it will not arrive, skip it.',
  relevant_date: '2026-03-05',
  amount_inr: '3000.00',
  evidence: [
    { key: 'occurrence_id', kind: 'ID', value: '5d2e8f1a-3b4c-4d5e-8f6a-7b8c9d0e1f2a' },
    { key: 'account_id', kind: 'ID', value: '9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d' },
    { key: 'account_name', kind: 'TEXT', value: 'HDFC' },
    { key: 'title', kind: 'TEXT', value: 'Freelance' },
    { key: 'expected_date', kind: 'DATE', value: '2026-03-05' },
    { key: 'expected_amount_inr', kind: 'INR', value: '3000.00' },
    { key: 'days_overdue', kind: 'INT', value: 10 },
  ],
};

/** Counts as the server makes them: every alert, every category in rank order. */
export function alertsSummary(alerts: FinancialAlert[]): AlertsSummary {
  const count = (severity: string) => alerts.filter((a) => a.severity === severity).length;
  return {
    total_count: alerts.length,
    critical_count: count('CRITICAL'),
    warning_count: count('WARNING'),
    info_count: count('INFO'),
    by_category: Object.fromEntries(
      ALERT_CATEGORY_ORDER.map((c) => [c, alerts.filter((a) => a.category === c).length]),
    ) as Record<AlertCategory, number>,
  };
}

/** d0 = 2026-03-15, 30-day horizon: one critical, one warning and one info alert. */
export function alertsResponse(overrides: Partial<AlertsResponse> = {}): AlertsResponse {
  const alerts = [SHORTFALL_ALERT, BUDGET_ALERT, OVERDUE_INCOME_ALERT];
  return {
    as_of: '2026-03-15T06:00:00Z',
    d0: '2026-03-15',
    timezone: 'Asia/Kolkata',
    horizon_days: 30,
    horizon_end_date: '2026-04-14',
    income_certainty: 'CONFIRMED_ONLY',
    includes_estimated_income: false,
    safety_buffer_inr: '1000.00',
    severity_filter: null,
    category_filter: null,
    summary: alertsSummary(alerts),
    filtered_count: alerts.length,
    alerts,
    ...overrides,
  };
}

// --- Milestone 10: audit events -------------------------------------------------------------

export function auditEvent(overrides: Partial<AuditEvent> = {}): AuditEvent {
  return {
    id: 'evt-1',
    event_type: 'transaction.created',
    entity_type: 'transaction',
    entity_id: 'txn-0001-aaaa-bbbb',
    request_id: 'req-12345678',
    idempotency_key: '3f0c9a52-6d2e-4bb0-9a43-6e8f1d2c7b10',
    metadata: {
      account_id: 'acc-11112222-3333',
      amount_inr: '1250.50',
      category_id: null,
      status: 'POSTED',
      txn_date: '2026-03-14',
      txn_type: 'EXPENSE',
    },
    created_at: '2026-03-15T06:00:05.123456Z',
    ...overrides,
  };
}

export const VOID_EVENT = auditEvent({
  id: 'evt-2',
  event_type: 'transaction.voided',
  idempotency_key: null,
  metadata: {
    account_id: 'acc-11112222-3333',
    amount_inr: '1250.50',
    status_to: 'VOIDED',
    txn_date: '2026-03-14',
    txn_type: 'EXPENSE',
  },
  created_at: '2026-03-15T07:30:00Z',
});

export const IMPORT_EVENT = auditEvent({
  id: 'evt-3',
  event_type: 'csv_import.committed',
  entity_type: 'csv_import_batch',
  idempotency_key: null,
  metadata: {
    account_id: 'acc-11112222-3333',
    duplicate_rows: 1,
    error_rows: 0,
    imported_rows: 4,
    skipped_rows: 1,
    status_to: 'COMMITTED',
    total_rows: 6,
  },
  created_at: '2026-03-15T08:00:00Z',
});

export function auditEventsPage(overrides: Partial<AuditEventsPage> = {}): AuditEventsPage {
  const items = overrides.items ?? [IMPORT_EVENT, VOID_EVENT, auditEvent()];
  return { items, total_count: items.length, limit: 25, offset: 0, ...overrides };
}

// --- Milestone 11: account deletion ---------------------------------------------------------

export function deletionRequest(overrides: Partial<DeletionRequest> = {}): DeletionRequest {
  return {
    id: 'del-1',
    status: 'PENDING_AUTH_DELETION',
    requested_at: '2026-12-21T10:00:00Z',
    auth_deleted_at: null,
    completed_at: null,
    failed_at: null,
    failure_stage: null,
    attempt_count: 0,
    ...overrides,
  };
}
