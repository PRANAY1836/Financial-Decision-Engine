import { describe, expect, it } from 'vitest';

import type { Profile } from './apiClient.ts';
import { buildProfileUpdate, normalizeInrInput, toFormValues } from './profileForm.ts';

const PROFILE: Profile = {
  user_id: '6f1c2b8e-1d3a-4c5e-9f00-0123456789ab',
  display_name: null,
  timezone: 'Asia/Kolkata',
  currency_code: 'INR',
  safety_buffer_inr: '0.00',
  default_horizon_days: 30,
  default_income_certainty: 'CONFIRMED_ONLY',
  created_at: '2026-12-13T10:00:00Z',
  updated_at: '2026-12-13T10:00:00Z',
};

describe('normalizeInrInput', () => {
  it.each([
    ['0', '0.00'],
    ['1500', '1500.00'],
    ['12.5', '12.50'],
    ['007.10', '7.10'],
    ['1,25,000.75', '125000.75'],
    ['999999999999.99', '999999999999.99'],
  ])('%s -> %s', (raw, expected) => {
    expect(normalizeInrInput(raw)).toBe(expected);
  });

  it.each(['', '-1', '1.005', '1e3', 'abc', '1000000000000.00', '.5'])('rejects %s', (raw) => {
    expect(normalizeInrInput(raw)).toBeNull();
  });
});

describe('buildProfileUpdate', () => {
  it('returns only changed fields, with money as a decimal string', () => {
    const values = {
      ...toFormValues(PROFILE),
      displayName: '  Asha ',
      safetyBufferInr: '2500.5',
      defaultHorizonDays: '90',
    };
    expect(buildProfileUpdate(PROFILE, values)).toEqual({
      ok: true,
      changes: { display_name: 'Asha', safety_buffer_inr: '2500.50', default_horizon_days: 90 },
    });
  });

  it('returns no changes when nothing differs', () => {
    expect(buildProfileUpdate(PROFILE, toFormValues(PROFILE))).toEqual({ ok: true, changes: {} });
  });

  it('reports field errors for invalid input', () => {
    const result = buildProfileUpdate(PROFILE, {
      ...toFormValues(PROFILE),
      safetyBufferInr: '-5',
      defaultHorizonDays: '366',
      timezone: ' ',
    });
    expect(result.ok).toBe(false);
    expect(result.ok ? {} : Object.keys(result.errors).sort()).toEqual([
      'defaultHorizonDays',
      'safetyBufferInr',
      'timezone',
    ]);
  });
});
