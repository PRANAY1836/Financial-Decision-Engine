/** Pure helpers for the Profile & Defaults form (string-based money, no floats). */
import type { IncomeCertainty, Profile, ProfileUpdate } from './apiClient.ts';

export interface ProfileFormValues {
  displayName: string;
  safetyBufferInr: string;
  defaultHorizonDays: string;
  timezone: string;
  defaultIncomeCertainty: IncomeCertainty;
}

const INR_INPUT = /^(-)?(\d{1,12})(?:\.(\d{1,2}))?$/;
const HORIZON_INPUT = /^\d{1,3}$/;

/**
 * "1500" -> "1500.00", "12.5" -> "12.50"; null when not a valid NUMERIC(14,2).
 * Negative amounts ("-250" -> "-250.00") are accepted only with `allowNegative`.
 */
export function normalizeInrInput(
  raw: string,
  { allowNegative = false }: { allowNegative?: boolean } = {},
): string | null {
  const match = INR_INPUT.exec(raw.trim().replaceAll(',', ''));
  if (!match || (match[1] && !allowNegative)) {
    return null;
  }
  const whole = (match[2] ?? '0').replace(/^0+(?=\d)/, '');
  const fraction = (match[3] ?? '').padEnd(2, '0');
  const negative = match[1] !== undefined && /[1-9]/.test(whole + fraction);
  return `${negative ? '-' : ''}${whole}.${fraction}`;
}

export function toFormValues(profile: Profile): ProfileFormValues {
  return {
    displayName: profile.display_name ?? '',
    safetyBufferInr: profile.safety_buffer_inr,
    defaultHorizonDays: String(profile.default_horizon_days),
    timezone: profile.timezone,
    defaultIncomeCertainty: profile.default_income_certainty,
  };
}

export type BuildResult =
  | { ok: true; changes: ProfileUpdate }
  | { ok: false; errors: Partial<Record<keyof ProfileFormValues, string>> };

/** Validate the form and return only the fields that differ from the saved profile. */
export function buildProfileUpdate(profile: Profile, values: ProfileFormValues): BuildResult {
  const errors: Partial<Record<keyof ProfileFormValues, string>> = {};
  const changes: ProfileUpdate = {};

  const displayName = values.displayName.trim();
  if (displayName.length > 120) {
    errors.displayName = 'Use at most 120 characters.';
  } else if ((displayName || null) !== profile.display_name) {
    changes.display_name = displayName || null;
  }

  const buffer = normalizeInrInput(values.safetyBufferInr);
  if (buffer === null) {
    errors.safetyBufferInr = 'Enter an amount of 0 or more with at most 2 decimal places.';
  } else if (buffer !== profile.safety_buffer_inr) {
    changes.safety_buffer_inr = buffer;
  }

  const horizonText = values.defaultHorizonDays.trim();
  const horizon = HORIZON_INPUT.test(horizonText) ? Number(horizonText) : Number.NaN;
  if (!Number.isInteger(horizon) || horizon < 1 || horizon > 365) {
    errors.defaultHorizonDays = 'Enter a whole number of days from 1 to 365.';
  } else if (horizon !== profile.default_horizon_days) {
    changes.default_horizon_days = horizon;
  }

  const timezone = values.timezone.trim();
  if (!timezone) {
    errors.timezone = 'Choose a timezone.';
  } else if (timezone !== profile.timezone) {
    changes.timezone = timezone;
  }

  if (values.defaultIncomeCertainty !== profile.default_income_certainty) {
    changes.default_income_certainty = values.defaultIncomeCertainty;
  }

  return Object.keys(errors).length > 0 ? { ok: false, errors } : { ok: true, changes };
}

export function listTimezones(): string[] {
  try {
    return Intl.supportedValuesOf('timeZone');
  } catch {
    return ['Asia/Kolkata', 'UTC'];
  }
}
