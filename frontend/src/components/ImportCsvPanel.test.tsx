import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AuthProvider } from '../auth/AuthProvider.tsx';
import { fakeAuthGateway, TEST_SESSION } from '../test/fakeAuthGateway.ts';
import {
  account,
  envelope,
  importBatch,
  importBatchSummary,
  importRow,
  jsonResponse,
  sentJson,
  type FetchFn,
} from '../test/fixtures.ts';
import { ImportCsvPanel } from './ImportCsvPanel.tsx';

const BASE = 'http://localhost:8000/api/v1';
const PREVIEW = `${BASE}/imports/csv/preview?account_id=acc-1&filename=december.csv`;

type Handler = (url: string, init: RequestInit) => Response | undefined;

function routes(handler: Handler = () => undefined) {
  const fetchMock = vi.fn<FetchFn>((url, init) => {
    const handled = handler(url, init);
    if (handled) {
      return Promise.resolve(handled);
    }
    if (url.startsWith(`${BASE}/accounts`)) {
      return Promise.resolve(jsonResponse(200, [account()]));
    }
    return Promise.resolve(jsonResponse(200, []));
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

function renderPanel() {
  render(
    <AuthProvider gateway={fakeAuthGateway(TEST_SESSION).gateway}>
      <ImportCsvPanel accessToken={TEST_SESSION.accessToken} />
    </AuthProvider>,
  );
}

async function upload(content = 'Date,Title,Amount\n', name = 'december.csv') {
  const form = await screen.findByRole('form', { name: 'Upload a statement' });
  await within(form).findByRole('option', { name: 'HDFC Savings' });
  fireEvent.change(within(form).getByLabelText('Account'), {
    target: { value: 'acc-1' },
  });
  const file = new File([content], name, { type: 'text/csv' });
  fireEvent.change(within(form).getByLabelText('CSV file'), {
    target: { files: [file] },
  });
  fireEvent.click(within(form).getByRole('button', { name: 'Preview import' }));
  return file;
}

describe('ImportCsvPanel', () => {
  beforeEach(() => {
    vi.stubEnv('VITE_API_BASE_URL', 'http://localhost:8000');
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('previews a file with Valid, Duplicate and Error badges', async () => {
    const fetchMock = routes((url) =>
      url === PREVIEW ? jsonResponse(201, importBatch()) : undefined,
    );
    renderPanel();
    const file = await upload();

    const table = await screen.findByRole('table', { name: 'Import rows' });
    const [, init] = fetchMock.mock.calls.find(([url]) => url === PREVIEW) ?? [];
    expect(init?.method).toBe('POST');
    expect(init?.body).toBe(file);
    expect((init?.headers as Record<string, string>)['Content-Type']).toBe('text/csv');

    expect(screen.getByText(/4 rows: 2 valid, 1 duplicate, 1 with errors/)).toBeInTheDocument();
    const row1 = within(table).getByRole('row', { name: 'Row 1' });
    expect(within(row1).getByText('Valid')).toBeInTheDocument();
    expect(within(row1).getByText('₹1,250.50')).toBeInTheDocument();
    expect(within(row1).getByText('Expense')).toBeInTheDocument();
    const row3 = within(table).getByRole('row', { name: 'Row 3' });
    expect(within(row3).getByText('Duplicate')).toBeInTheDocument();
    expect(within(row3).queryByRole('checkbox')).toBeNull();
    const row4 = within(table).getByRole('row', { name: 'Row 4' });
    expect(within(row4).getByText('Error')).toBeInTheDocument();
    expect(within(row4).getByText(/not a real calendar date/)).toBeInTheDocument();
    expect(screen.getByText('2 rows will become transactions.')).toBeInTheDocument();
  });

  it('commits with the skipped rows and shows a confirmation', async () => {
    const committed = importBatch({
      status: 'COMMITTED',
      imported_rows: 1,
      committed_at: '2026-12-15T06:05:00Z',
      rows: [
        importRow({ status: 'IMPORTED', created_transaction_id: 'txn-9' }),
        importRow({ id: 'row-2', row_number: 2, status: 'SKIPPED' }),
      ],
    });
    const fetchMock = routes((url) => {
      if (url === PREVIEW) {
        return jsonResponse(201, importBatch());
      }
      if (url === `${BASE}/imports/csv/batch-1/commit`) {
        return jsonResponse(200, committed);
      }
      return undefined;
    });
    renderPanel();
    await upload();
    const table = await screen.findByRole('table', { name: 'Import rows' });

    fireEvent.click(within(table).getByLabelText('Import row 2'));
    expect(screen.getByText('1 row will become transactions.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Commit Import' }));

    expect(await screen.findByRole('status')).toHaveTextContent(
      'Imported 1 transaction from december.csv.',
    );
    const [, init] =
      fetchMock.mock.calls.find(([url]) => url === `${BASE}/imports/csv/batch-1/commit`) ?? [];
    expect(sentJson(init)).toEqual({ skip_row_ids: ['row-2'] });
    expect(screen.getByRole('heading', { name: /Imported — HDFC Savings/ })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Commit Import' })).toBeNull();
    expect(screen.getByText('Imported')).toBeInTheDocument();
    expect(screen.getByText('Skipped')).toBeInTheDocument();
  });

  it('disables Commit Import when every valid row is skipped', async () => {
    routes((url) => (url === PREVIEW ? jsonResponse(201, importBatch()) : undefined));
    renderPanel();
    await upload();
    const table = await screen.findByRole('table', { name: 'Import rows' });
    fireEvent.click(within(table).getByLabelText('Import row 1'));
    fireEvent.click(within(table).getByLabelText('Import row 2'));
    expect(screen.getByRole('button', { name: 'Commit Import' })).toBeDisabled();
    expect(screen.getByText('No rows selected to import.')).toBeInTheDocument();
  });

  it('validates the form and refuses files over 2 MB before uploading', async () => {
    const fetchMock = routes();
    renderPanel();
    const form = await screen.findByRole('form', {
      name: 'Upload a statement',
    });
    fireEvent.click(within(form).getByRole('button', { name: 'Preview import' }));
    expect(await within(form).findByText(/Choose the account/)).toBeInTheDocument();
    expect(within(form).getByText('Choose a CSV file.')).toBeInTheDocument();

    await upload('x'.repeat(2 * 1024 * 1024 + 1));
    expect(await within(form).findByText(/larger than 2 MB/)).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([url]) => url.includes('/preview'))).toBe(false);
  });

  it('shows the server CSV errors inline', async () => {
    routes((url) =>
      url === PREVIEW ? jsonResponse(422, envelope('CSV_HEADER_NOT_RECOGNIZED', 'raw')) : undefined,
    );
    renderPanel();
    await upload();
    expect(await screen.findByRole('alert')).toHaveTextContent(
      /header row needs a date column.*CSV_HEADER_NOT_RECOGNIZED/,
    );
  });

  it('lists recent imports and reopens one', async () => {
    const summary = importBatchSummary();
    const fetchMock = routes((url) => {
      if (url === `${BASE}/imports/csv`) {
        return jsonResponse(200, [summary]);
      }
      if (url === `${BASE}/imports/csv/batch-1`) {
        return jsonResponse(200, importBatch());
      }
      return undefined;
    });
    renderPanel();
    const item = await screen.findByRole('listitem', { name: 'december.csv' });
    expect(within(item).getByText('Not committed')).toBeInTheDocument();
    fireEvent.click(within(item).getByRole('button', { name: 'Open december.csv' }));
    expect(await screen.findByRole('table', { name: 'Import rows' })).toBeInTheDocument();
    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(`${BASE}/imports/csv/batch-1`, expect.anything());
    });
  });

  it('asks for an account first when there is none', async () => {
    routes((url) => (url.startsWith(`${BASE}/accounts`) ? jsonResponse(200, []) : undefined));
    renderPanel();
    expect(await screen.findByText(/Add an account first/)).toBeInTheDocument();
  });

  it('replaces the panel when the account is being deleted', async () => {
    routes((url) =>
      url.startsWith(`${BASE}/imports`)
        ? jsonResponse(403, envelope('ACCOUNT_DELETION_IN_PROGRESS', 'locked'))
        : undefined,
    );
    renderPanel();
    expect(await screen.findByText('Account deletion in progress')).toBeInTheDocument();
  });
});
