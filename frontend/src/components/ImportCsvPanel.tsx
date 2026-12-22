import { useCallback, useEffect, useState } from 'react';

import {
  commitCsvImport,
  getImportBatch,
  listAccounts,
  listImportBatches,
  MAX_CSV_BYTES,
  previewCsvImport,
  type Account,
  type ImportBatch,
  type ImportBatchDetail,
  type ImportRowStatus,
} from '../lib/apiClient.ts';
import {
  describeApiError,
  sessionProblem,
  type DescribedError,
  type SessionProblem,
} from '../lib/apiErrors.ts';
import { formatINR } from '../lib/formatters.ts';
import { IMPORT_ROW_STATUS_LABELS, TXN_TYPE_LABELS } from '../lib/labels.ts';
import { Field, inputClass, primaryButton, secondaryButton } from './formControls.tsx';
import { SkeletonCard } from './ui.tsx';
import { InlineError, SessionNotice } from './SessionNotice.tsx';

const ROW_BADGE: Record<ImportRowStatus, string> = {
  VALID: 'bg-emerald-500/10 text-emerald-300',
  DUPLICATE: 'bg-amber-500/10 text-amber-300',
  ERROR: 'bg-rose-500/10 text-rose-300',
  IMPORTED: 'bg-emerald-500/20 text-emerald-300',
  SKIPPED: 'bg-slate-100 text-slate-600',
};

function Summary({ batch }: { batch: ImportBatch }) {
  return (
    <p className="text-sm text-slate-600">
      {batch.filename} · {String(batch.total_rows)} rows: {String(batch.valid_rows)} valid,{' '}
      {String(batch.duplicate_rows)} duplicate, {String(batch.error_rows)} with errors
      {batch.status === 'COMMITTED' ? ` · ${String(batch.imported_rows)} imported` : ''}
    </p>
  );
}

function PreviewTable({
  batch,
  skipped,
  busy,
  onToggle,
}: {
  batch: ImportBatchDetail;
  skipped: ReadonlySet<string>;
  busy: boolean;
  onToggle: (rowId: string) => void;
}) {
  const editable = batch.status === 'PREVIEWED';
  return (
    <div className="overflow-x-auto">
      <table aria-label="Import rows" className="min-w-full text-left text-sm">
        <thead className="border-b border-slate-200 text-xs text-slate-500">
          <tr>
            <th className="py-1 pr-2">Row</th>
            <th className="py-1 pr-2">Date</th>
            <th className="py-1 pr-2">Description</th>
            <th className="py-1 pr-2">Type</th>
            <th className="py-1 pr-2 text-right">Amount</th>
            <th className="py-1 pr-2">Status</th>
            {editable ? <th className="py-1">Import?</th> : null}
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {batch.rows.map((row) => (
            <tr key={row.id} aria-label={`Row ${String(row.row_number)}`}>
              <td className="py-1 pr-2 tabular-nums">{row.row_number}</td>
              <td className="py-1 pr-2">{row.parsed_txn_date ?? '—'}</td>
              <td className="py-1 pr-2">
                {row.parsed_merchant_or_title ?? '—'}
                {row.error_message ? (
                  <p className="text-xs text-slate-500">{row.error_message}</p>
                ) : null}
              </td>
              <td className="py-1 pr-2">
                {row.parsed_txn_type ? TXN_TYPE_LABELS[row.parsed_txn_type] : '—'}
              </td>
              <td className="py-1 pr-2 text-right tabular-nums">
                {row.parsed_amount_inr ? formatINR(row.parsed_amount_inr) : '—'}
              </td>
              <td className="py-1 pr-2">
                <span
                  className={`rounded px-1.5 py-0.5 text-xs font-medium ${ROW_BADGE[row.status]}`}
                >
                  {IMPORT_ROW_STATUS_LABELS[row.status]}
                </span>
              </td>
              {editable ? (
                <td className="py-1">
                  {row.status === 'VALID' ? (
                    <input
                      type="checkbox"
                      aria-label={`Import row ${String(row.row_number)}`}
                      checked={!skipped.has(row.id)}
                      disabled={busy}
                      onChange={() => {
                        onToggle(row.id);
                      }}
                    />
                  ) : null}
                </td>
              ) : null}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function ImportCsvPanel({ accessToken }: { accessToken: string }) {
  const [accounts, setAccounts] = useState<Account[] | null>(null);
  const [batches, setBatches] = useState<ImportBatch[] | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [problem, setProblem] = useState<SessionProblem>(null);
  const [accountId, setAccountId] = useState('');
  const [file, setFile] = useState<File | null>(null);
  const [fieldErrors, setFieldErrors] = useState<{
    account?: string;
    file?: string;
  }>({});
  const [preview, setPreview] = useState<ImportBatchDetail | null>(null);
  const [skipped, setSkipped] = useState<ReadonlySet<string>>(new Set());
  const [confirmation, setConfirmation] = useState<string | null>(null);
  const [error, setError] = useState<DescribedError | null>(null);
  const [busy, setBusy] = useState(false);

  const handleSessionProblem = useCallback((caught: unknown): boolean => {
    const found = sessionProblem(caught);
    if (found) {
      setProblem(found);
      return true;
    }
    return false;
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    listAccounts(accessToken, { signal: controller.signal })
      .then(setAccounts)
      .catch((caught: unknown) => {
        if (!controller.signal.aborted && !handleSessionProblem(caught)) {
          setError(describeApiError(caught));
        }
      });
    return () => {
      controller.abort();
    };
  }, [accessToken, handleSessionProblem]);

  useEffect(() => {
    const controller = new AbortController();
    listImportBatches(accessToken, controller.signal)
      .then(setBatches)
      .catch((caught: unknown) => {
        if (!controller.signal.aborted && !handleSessionProblem(caught)) {
          setError(describeApiError(caught));
        }
      });
    return () => {
      controller.abort();
    };
  }, [accessToken, reloadKey, handleSessionProblem]);

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (caught: unknown) {
      if (!handleSessionProblem(caught)) {
        setError(describeApiError(caught));
      }
    } finally {
      setBusy(false);
    }
  }

  function show(batch: ImportBatchDetail) {
    setPreview(batch);
    setSkipped(new Set());
  }

  async function submitPreview() {
    const errors: { account?: string; file?: string } = {};
    if (!accountId) {
      errors.account = 'Choose the account this statement belongs to.';
    }
    if (!file) {
      errors.file = 'Choose a CSV file.';
    } else if (file.size > MAX_CSV_BYTES) {
      errors.file = 'That file is larger than 2 MB. Split it into smaller files.';
    }
    setFieldErrors(errors);
    if (errors.account || errors.file || !file) {
      return;
    }
    setConfirmation(null);
    await run(async () => {
      show(await previewCsvImport(accessToken, accountId, file, file.name));
      setReloadKey((key) => key + 1);
    });
  }

  async function commit(batch: ImportBatchDetail) {
    await run(async () => {
      const committed = await commitCsvImport(accessToken, batch.id, [...skipped]);
      show(committed);
      const count = committed.imported_rows;
      setConfirmation(
        `Imported ${String(count)} transaction${count === 1 ? '' : 's'} from ${committed.filename}.`,
      );
      setReloadKey((key) => key + 1);
    });
  }

  if (problem) {
    return <SessionNotice problem={problem} />;
  }

  const activeAccounts = accounts ?? [];
  const toImport = preview
    ? preview.rows.filter((row) => row.status === 'VALID' && !skipped.has(row.id)).length
    : 0;
  const accountName = (id: string) =>
    activeAccounts.find((account) => account.id === id)?.name ?? 'Archived account';

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-lg font-semibold">Import CSV</h2>
        <p className="mt-1 text-sm text-slate-600">
          Upload a bank statement exported as CSV (UTF-8, up to 2 MB and 2,000 rows). Nothing is
          saved as a transaction until you commit the preview.
        </p>
      </div>

      <section aria-labelledby="upload-heading" className="rounded-xl border border-line bg-card shadow-xs p-4">
        <h3 id="upload-heading" className="mb-3 font-medium">
          Upload a statement
        </h3>
        {accounts !== null && activeAccounts.length === 0 ? (
          <p className="text-sm text-slate-600">Add an account first, then import into it.</p>
        ) : (
          <form
            aria-label="Upload a statement"
            className="grid gap-3 sm:grid-cols-[1fr_1fr_auto] sm:items-end"
            onSubmit={(event) => {
              event.preventDefault();
              void submitPreview();
            }}
            noValidate
          >
            <Field label="Account" error={fieldErrors.account}>
              <select
                className={inputClass}
                name="import_account"
                value={accountId}
                onChange={(event) => {
                  setAccountId(event.target.value);
                }}
              >
                <option value="">Choose…</option>
                {activeAccounts.map((account) => (
                  <option key={account.id} value={account.id}>
                    {account.name}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="CSV file" error={fieldErrors.file}>
              <input
                type="file"
                className={inputClass}
                name="import_file"
                accept=".csv,text/csv"
                onChange={(event) => {
                  setFile(event.target.files?.[0] ?? null);
                }}
              />
            </Field>
            <button type="submit" className={primaryButton} disabled={busy}>
              Preview import
            </button>
          </form>
        )}
      </section>

      <InlineError error={error} />
      {confirmation ? (
        <p role="status" className="rounded-md bg-emerald-500/10 p-3 text-sm text-emerald-300">
          {confirmation}
        </p>
      ) : null}

      {preview ? (
        <section aria-labelledby="preview-heading" className="space-y-3">
          <h3 id="preview-heading" className="font-medium">
            {preview.status === 'COMMITTED' ? 'Imported' : 'Preview'} —{' '}
            {accountName(preview.account_id)}
          </h3>
          <Summary batch={preview} />
          <PreviewTable
            batch={preview}
            skipped={skipped}
            busy={busy}
            onToggle={(rowId) => {
              setSkipped((current) => {
                const next = new Set(current);
                if (next.has(rowId)) {
                  next.delete(rowId);
                } else {
                  next.add(rowId);
                }
                return next;
              });
            }}
          />
          {preview.status === 'PREVIEWED' ? (
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                className={primaryButton}
                disabled={busy || toImport === 0}
                onClick={() => {
                  void commit(preview);
                }}
              >
                Commit Import
              </button>
              <button
                type="button"
                className={secondaryButton}
                disabled={busy}
                onClick={() => {
                  setPreview(null);
                }}
              >
                Close
              </button>
              <p className="text-xs text-slate-500">
                {toImport === 0
                  ? 'No rows selected to import.'
                  : `${String(toImport)} row${toImport === 1 ? '' : 's'} will become transactions.`}
              </p>
            </div>
          ) : null}
        </section>
      ) : null}

      <section aria-labelledby="imports-heading" className="space-y-3">
        <h3 id="imports-heading" className="font-medium">
          Recent imports
        </h3>
        {batches === null ? <SkeletonCard label="Loading imports…" lines={3} /> : null}
        {batches !== null && batches.length === 0 ? (
          <p className="text-sm text-slate-500">No imports yet.</p>
        ) : null}
        {batches !== null && batches.length > 0 ? (
          <ul aria-label="Recent imports" className="divide-y divide-slate-100 text-sm">
            {batches.map((batch) => (
              <li
                key={batch.id}
                aria-label={batch.filename}
                className="flex flex-wrap items-center justify-between gap-2 py-2"
              >
                <div>
                  <p className="font-medium">
                    {batch.filename}{' '}
                    <span className="text-xs font-normal text-slate-500">
                      {batch.status === 'COMMITTED' ? 'Committed' : 'Not committed'}
                    </span>
                  </p>
                  <Summary batch={batch} />
                </div>
                <button
                  type="button"
                  className={secondaryButton}
                  disabled={busy}
                  aria-label={`Open ${batch.filename}`}
                  onClick={() => {
                    setConfirmation(null);
                    void run(async () => {
                      show(await getImportBatch(accessToken, batch.id));
                    });
                  }}
                >
                  Open
                </button>
              </li>
            ))}
          </ul>
        ) : null}
      </section>
    </div>
  );
}
