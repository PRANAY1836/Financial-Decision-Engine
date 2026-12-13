/**
 * Pure helpers for the "Record snapshot" form (string money, no floats).
 *
 * START_OF_DAY / END_OF_DAY send only a calendar date: the API interprets it in
 * the profile timezone. AS_OF_TIMESTAMP sends an exact instant: the wall-clock
 * value typed into the form is read in the browser's timezone, and that same
 * timezone and its local date are sent along, so date and instant always agree.
 */
import type { BalanceBasis, BoundaryMode, SnapshotCreate } from './apiClient.ts';
import { normalizeInrInput } from './profileForm.ts';

export interface SnapshotFormValues {
  balanceInr: string;
  balanceBasis: BalanceBasis;
  boundaryMode: BoundaryMode;
  /** YYYY-MM-DD, used by START_OF_DAY and END_OF_DAY. */
  snapshotDate: string;
  /** datetime-local value (YYYY-MM-DDTHH:mm[:ss]), used by AS_OF_TIMESTAMP. */
  snapshotDateTime: string;
  note: string;
}

export type SnapshotFieldErrors = Partial<Record<keyof SnapshotFormValues, string>>;

export type SnapshotBuildResult =
  | { ok: true; body: SnapshotCreate }
  | { ok: false; errors: SnapshotFieldErrors };

const DATE_INPUT = /^\d{4}-\d{2}-\d{2}$/;
const DATETIME_INPUT = /^(\d{4}-\d{2}-\d{2})T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,3})?)?$/;

export function browserTimezone(): string {
  return Intl.DateTimeFormat().resolvedOptions().timeZone;
}

/** Today's date (YYYY-MM-DD) in the given IANA timezone. */
export function localDate(timezone: string, now: Date = new Date()): string {
  return new Intl.DateTimeFormat('en-CA', {
    timeZone: timezone,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).format(now);
}

export function emptySnapshotForm(timezone: string, now: Date = new Date()): SnapshotFormValues {
  const today = localDate(timezone, now);
  return {
    balanceInr: '',
    balanceBasis: 'AVAILABLE',
    boundaryMode: 'END_OF_DAY',
    snapshotDate: today,
    snapshotDateTime: '',
    note: '',
  };
}

export function buildSnapshotCreate(
  values: SnapshotFormValues,
  timezone: string = browserTimezone(),
): SnapshotBuildResult {
  const errors: SnapshotFieldErrors = {};
  const balance = normalizeInrInput(values.balanceInr, { allowNegative: true });
  if (balance === null) {
    errors.balanceInr = 'Enter an amount such as 12500.50 (at most 2 decimal places).';
  }

  const note = values.note.trim();
  if (note.length > 280) {
    errors.note = 'Use at most 280 characters.';
  }

  let dateFields: Pick<SnapshotCreate, 'snapshot_date' | 'snapshot_time_at' | 'snapshot_timezone'> =
    { snapshot_date: values.snapshotDate };
  if (values.boundaryMode === 'AS_OF_TIMESTAMP') {
    const match = DATETIME_INPUT.exec(values.snapshotDateTime.trim());
    const instant = match ? new Date(values.snapshotDateTime.trim()) : null;
    if (!match || !instant || Number.isNaN(instant.getTime())) {
      errors.snapshotDateTime = 'Choose the date and time of this balance.';
    } else {
      dateFields = {
        snapshot_date: match[1] ?? '',
        snapshot_time_at: instant.toISOString(),
        snapshot_timezone: timezone,
      };
    }
  } else if (!DATE_INPUT.test(values.snapshotDate)) {
    errors.snapshotDate = 'Choose the date of this balance.';
  }

  if (Object.keys(errors).length > 0 || balance === null) {
    return { ok: false, errors };
  }
  return {
    ok: true,
    body: {
      balance_inr: balance,
      balance_basis: values.balanceBasis,
      boundary_mode: values.boundaryMode,
      ...dateFields,
      ...(note ? { note } : {}),
    },
  };
}
