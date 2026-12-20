import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AuthProvider } from '../auth/AuthProvider.tsx';
import type { Occurrence, RecurringRule } from '../lib/apiClient.ts';
import { fakeAuthGateway, TEST_SESSION } from '../test/fakeAuthGateway.ts';
import {
  account,
  category,
  envelope,
  jsonResponse,
  matchCandidate,
  occurrence,
  recurringRule,
  ruleWrite,
  sentJson,
  transaction,
  type FetchFn,
} from '../test/fixtures.ts';
import { RecurringPanel } from './RecurringPanel.tsx';

const BASE = 'http://localhost:8000/api/v1';
const ACCOUNTS = [account({ id: 'acc-1', name: 'HDFC Savings' })];
const CATEGORIES = [
  category({ id: 'cat-1', name: 'Rent' }),
  category({ id: 'cat-2', name: 'Salary', kind: 'INCOME' }),
];
const RULES: RecurringRule[] = [
  recurringRule(),
  recurringRule({
    id: 'rule-2',
    title: 'Salary',
    rule_type: 'INCOME',
    certainty: 'CONFIRMED',
    amount_inr: '90000.00',
  }),
];
const OCCURRENCES: Occurrence[] = [
  occurrence({ id: 'occ-old', expected_date: '2026-11-30', is_overdue: true }),
  occurrence({ id: 'occ-1' }),
  occurrence({
    id: 'occ-2',
    rule_id: 'rule-2',
    title: 'Salary',
    occurrence_type: 'INCOME',
    certainty: 'ESTIMATED',
    expected_date: '2027-01-01',
    expected_amount_inr: '90000.00',
  }),
];

type Handler = (url: string, init: RequestInit) => Response | undefined;

function routes(handler: Handler = () => undefined) {
  const fetchMock = vi.fn<FetchFn>((url, init) => {
    const handled = handler(url, init);
    if (handled) {
      return Promise.resolve(handled);
    }
    if (url.startsWith(`${BASE}/accounts`)) {
      return Promise.resolve(jsonResponse(200, ACCOUNTS));
    }
    if (url.startsWith(`${BASE}/categories`)) {
      return Promise.resolve(jsonResponse(200, CATEGORIES));
    }
    if (url.startsWith(`${BASE}/recurring-rules`)) {
      return Promise.resolve(jsonResponse(200, RULES));
    }
    return Promise.resolve(jsonResponse(200, OCCURRENCES));
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

function posts(fetchMock: ReturnType<typeof routes>, suffix: string) {
  return fetchMock.mock.calls.filter(
    ([url, init]) => init.method === 'POST' && url.endsWith(suffix),
  );
}

function renderPanel() {
  render(
    <AuthProvider gateway={fakeAuthGateway(TEST_SESSION).gateway}>
      <RecurringPanel accessToken={TEST_SESSION.accessToken} />
    </AuthProvider>,
  );
}

describe('RecurringPanel', () => {
  beforeEach(() => {
    vi.stubEnv('VITE_API_BASE_URL', 'http://localhost:8000');
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-12-15T06:00:00Z'));
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it('lists overdue and upcoming pending items and the rules', async () => {
    const fetchMock = routes();
    renderPanel();

    const overdue = await screen.findByRole('list', { name: 'Overdue' });
    expect(within(overdue).getByText('Overdue')).toBeInTheDocument();
    expect(within(overdue).getByText('2026-11-30')).toBeInTheDocument();
    const upcoming = screen.getByRole('list', { name: 'Upcoming' });
    const salary = within(upcoming).getByRole('listitem', { name: 'Salary, 2027-01-01' });
    expect(within(salary).getByText('Estimated')).toBeInTheDocument();
    expect(within(salary).getByText(/\+ ₹90,000.00/)).toBeInTheDocument();

    const rules = screen.getByRole('list', { name: 'Recurring rules' });
    expect(within(rules).getAllByText(/Monthly from 2026-01-31/)).toHaveLength(2);
    expect(within(rules).getByText('Confirmed')).toBeInTheDocument();
    // Pending items up to 60 days ahead of the browser's date.
    expect(fetchMock).toHaveBeenCalledWith(
      `${BASE}/occurrences?to_date=2027-02-13&status=PENDING&limit=200`,
      expect.anything(),
    );
  });

  it('creates an income rule with a certainty and reports the scheduled count', async () => {
    const fetchMock = routes((url, init) =>
      init.method === 'POST' && url === `${BASE}/recurring-rules`
        ? jsonResponse(
            201,
            ruleWrite({ title: 'Salary', rule_type: 'INCOME', certainty: 'ESTIMATED' }),
          )
        : undefined,
    );
    renderPanel();
    const form = await screen.findByRole('form', { name: 'New recurring rule' });

    expect(within(form).queryByLabelText('Certainty')).toBeNull();
    fireEvent.change(within(form).getByLabelText('Type'), { target: { value: 'INCOME' } });
    fireEvent.change(within(form).getByLabelText('Certainty'), { target: { value: 'ESTIMATED' } });
    fireEvent.change(within(form).getByLabelText('Title'), { target: { value: 'Salary' } });
    fireEvent.change(within(form).getByLabelText('Amount (₹)'), { target: { value: '90000' } });
    fireEvent.change(within(form).getByLabelText('First date'), {
      target: { value: '2026-12-31' },
    });
    const categorySelect = within(form).getByLabelText('Category (optional)');
    expect(within(categorySelect).queryByRole('option', { name: 'Rent' })).toBeNull();
    fireEvent.change(categorySelect, { target: { value: 'cat-2' } });
    fireEvent.click(within(form).getByRole('button', { name: 'Save recurring rule' }));

    expect(
      await screen.findByText('Saved “Salary” and scheduled 13 upcoming item(s).'),
    ).toBeInTheDocument();
    expect(sentJson(posts(fetchMock, '/recurring-rules')[0]?.[1])).toEqual({
      account_id: 'acc-1',
      title: 'Salary',
      rule_type: 'INCOME',
      amount_inr: '90000.00',
      cadence: 'MONTHLY',
      anchor_date: '2026-12-31',
      certainty: 'ESTIMATED',
      category_id: 'cat-2',
    });
  });

  it('deactivates a rule', async () => {
    const fetchMock = routes((_url, init) =>
      init.method === 'PATCH'
        ? jsonResponse(
            200,
            ruleWrite({ is_active: false, materialized: { created: 0, updated: 0, skipped: 12 } }),
          )
        : undefined,
    );
    renderPanel();
    fireEvent.click(await screen.findByRole('button', { name: 'Deactivate Rent' }));
    expect(
      await screen.findByText('Deactivated “Rent”: 12 upcoming item(s) skipped.'),
    ).toBeInTheDocument();
    const patch = fetchMock.mock.calls.find(([, init]) => init.method === 'PATCH');
    expect(patch?.[0]).toBe(`${BASE}/recurring-rules/rule-1`);
    expect(sentJson(patch?.[1])).toEqual({ is_active: false });
  });

  it('matches a transaction using the scored candidates', async () => {
    const fetchMock = routes((url, init) => {
      if (url.endsWith('/match-candidates')) {
        return jsonResponse(200, [
          matchCandidate(),
          matchCandidate({
            transaction: transaction({
              id: 'txn-7',
              merchant_or_title: 'Landlord',
              txn_date: '2026-12-27',
            }),
            score: 41,
            band: 'LOW',
          }),
        ]);
      }
      if (init.method === 'POST' && url.endsWith('/settle-with-transaction')) {
        return jsonResponse(200, occurrence({ status: 'SETTLED_WITH_TXN' }));
      }
      return undefined;
    });
    renderPanel();
    fireEvent.click(
      await screen.findByRole('button', { name: 'Match transaction for Rent on 2026-12-31' }),
    );

    const picker = await screen.findByRole('region', { name: 'Match a transaction to Rent' });
    expect(await within(picker).findByText('100/100 · High confidence')).toBeInTheDocument();
    expect(within(picker).getByText('41/100 · Low confidence')).toBeInTheDocument();
    fireEvent.click(
      within(picker).getByRole('button', { name: 'Use Rent December on 2026-12-10' }),
    );

    expect(
      await screen.findByText('Settled “Rent” with a matched transaction.'),
    ).toBeInTheDocument();
    const [settle] = posts(fetchMock, '/occurrences/occ-1/settle-with-transaction');
    expect(sentJson(settle?.[1])).toEqual({ transaction_id: 'txn-9' });
  });

  it('marks an item settled manually and shows server errors', async () => {
    let attempt = 0;
    const fetchMock = routes((url, init) => {
      if (init.method === 'POST' && url.endsWith('/settle-manual')) {
        attempt += 1;
        return attempt === 1
          ? jsonResponse(422, envelope('SETTLEMENT_DATE_IN_FUTURE', 'raw'))
          : jsonResponse(200, occurrence({ status: 'SETTLED_MANUAL_NO_TXN' }));
      }
      return undefined;
    });
    renderPanel();
    fireEvent.click(
      await screen.findByRole('button', { name: 'Mark Rent on 2026-12-31 settled manually' }),
    );
    const form = screen.getByRole('form', { name: 'Mark Rent settled' });
    const today = within(form).getByLabelText<HTMLInputElement>('Settled on').value;
    expect(within(form).getByLabelText('Amount (₹)')).toHaveValue('25000.00');

    // Client-side: a date after today never reaches the server.
    fireEvent.change(within(form).getByLabelText('Settled on'), {
      target: { value: '2999-12-31' },
    });
    fireEvent.click(within(form).getByRole('button', { name: 'Mark settled' }));
    expect(
      await within(form).findByText('The settlement date cannot be later than today.'),
    ).toBeInTheDocument();
    expect(posts(fetchMock, '/settle-manual')).toHaveLength(0);

    // Server-side (profile timezone) rejection is shown inline, then a retry succeeds.
    fireEvent.change(within(form).getByLabelText('Settled on'), { target: { value: today } });
    fireEvent.change(within(form).getByLabelText('Note (optional)'), { target: { value: 'cash' } });
    fireEvent.click(within(form).getByRole('button', { name: 'Mark settled' }));
    expect(
      await within(form).findByText('The settlement date cannot be later than today.'),
    ).toBeInTheDocument();
    expect(posts(fetchMock, '/settle-manual')).toHaveLength(1);

    fireEvent.click(within(form).getByRole('button', { name: 'Mark settled' }));
    expect(await screen.findByText('Marked “Rent” settled.')).toBeInTheDocument();
    expect(sentJson(posts(fetchMock, '/occurrences/occ-1/settle-manual')[1]?.[1])).toEqual({
      settled_date: today,
      settled_amount_inr: '25000.00',
      settlement_note: 'cash',
    });
  });

  it('skips an item after confirmation', async () => {
    const fetchMock = routes((url, init) =>
      init.method === 'POST' && url.endsWith('/skip')
        ? jsonResponse(200, occurrence({ status: 'SKIPPED' }))
        : undefined,
    );
    renderPanel();
    fireEvent.click(await screen.findByRole('button', { name: 'Skip Rent on 2026-12-31' }));
    const dialog = screen.getByRole('alertdialog');
    expect(dialog).toHaveTextContent('Skip “Rent” on 2026-12-31?');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm skip' }));
    expect(await screen.findByText('Skipped “Rent” on 2026-12-31.')).toBeInTheDocument();
    await waitFor(() => {
      expect(posts(fetchMock, '/occurrences/occ-1/skip')).toHaveLength(1);
    });
  });

  it('replaces the panel when the session expired', async () => {
    routes(() => jsonResponse(401, envelope('UNAUTHORIZED', 'expired')));
    renderPanel();
    await waitFor(() => {
      expect(screen.queryByRole('heading', { name: 'Recurring & Upcoming' })).toBeNull();
    });
  });
});
