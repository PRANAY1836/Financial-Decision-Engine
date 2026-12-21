import { describe, expect, it } from 'vitest';

import { DELETION_STATUSES } from './apiClient.ts';
import {
  DELETION_STATUS_COPY,
  deletionSteps,
  isDeletionConfirmed,
  isDeletionInFlight,
} from './deletionView.ts';
import { deletionRequest } from '../test/fixtures.ts';

describe('deletion view helpers', () => {
  it('accepts only the exact confirmation phrase', () => {
    expect(isDeletionConfirmed('DELETE')).toBe(true);
    for (const text of ['', 'delete', 'Delete', ' DELETE', 'DELETE ', 'DELETED']) {
      expect(isDeletionConfirmed(text)).toBe(false);
    }
  });

  it('has copy for every status', () => {
    expect(Object.keys(DELETION_STATUS_COPY).sort()).toEqual([...DELETION_STATUSES].sort());
    expect(DELETION_STATUS_COPY.FAILED.tone).toBe('attention');
    expect(DELETION_STATUS_COPY.COMPLETED.tone).toBe('done');
  });

  it('refreshes only while the worker can still move the request', () => {
    expect(isDeletionInFlight(null)).toBe(false);
    expect(isDeletionInFlight(deletionRequest())).toBe(true);
    expect(isDeletionInFlight(deletionRequest({ status: 'AUTH_DELETED' }))).toBe(true);
    expect(isDeletionInFlight(deletionRequest({ status: 'FAILED' }))).toBe(false);
    expect(isDeletionInFlight(deletionRequest({ status: 'COMPLETED' }))).toBe(false);
  });

  it('maps the three steps to their timestamps', () => {
    const steps = deletionSteps(
      deletionRequest({ status: 'AUTH_DELETED', auth_deleted_at: '2026-12-21T10:01:00Z' }),
    );
    expect(steps.map((step) => [step.key, step.done, step.at])).toEqual([
      ['requested', true, '2026-12-21T10:00:00Z'],
      ['auth', true, '2026-12-21T10:01:00Z'],
      ['data', false, null],
    ]);
  });
});
