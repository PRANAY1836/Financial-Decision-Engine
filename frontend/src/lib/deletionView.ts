/** Presentation helpers for account deletion (Milestone 11). */

import { DELETION_CONFIRM_PHRASE, type DeletionRequest, type DeletionStatus } from './apiClient.ts';

export type DeletionTone = 'progress' | 'attention' | 'done';

export interface DeletionStatusCopy {
  label: string;
  description: string;
  tone: DeletionTone;
}

export const DELETION_STATUS_COPY: Record<DeletionStatus, DeletionStatusCopy> = {
  PENDING_AUTH_DELETION: {
    label: 'Deletion requested',
    description: 'Your request is queued. Next, your sign-in is removed.',
    tone: 'progress',
  },
  AUTH_DELETED: {
    label: 'Deleting your data',
    description: 'You can no longer sign in. Your financial data is being deleted now.',
    tone: 'progress',
  },
  FAILED: {
    label: 'Deletion paused',
    description:
      'Removing your sign-in did not succeed. An operator retries it; your data stays locked ' +
      'and unused until then.',
    tone: 'attention',
  },
  COMPLETED: {
    label: 'Account deleted',
    description: 'Your account and all of its financial data have been permanently deleted.',
    tone: 'done',
  },
};

/** Exactly the confirmation phrase: case-sensitive, no surrounding spaces. */
export function isDeletionConfirmed(text: string): boolean {
  return text === DELETION_CONFIRM_PHRASE;
}

/** Still moving without anyone's help: worth refreshing automatically. */
export function isDeletionInFlight(request: DeletionRequest | null): boolean {
  return request?.status === 'PENDING_AUTH_DELETION' || request?.status === 'AUTH_DELETED';
}

export interface DeletionStep {
  key: 'requested' | 'auth' | 'data';
  label: string;
  done: boolean;
  at: string | null;
}

/** The three steps of ADR-0009 as a checklist. */
export function deletionSteps(request: DeletionRequest): DeletionStep[] {
  return [
    { key: 'requested', label: 'Request received', done: true, at: request.requested_at },
    {
      key: 'auth',
      label: 'Sign-in removed',
      done: request.auth_deleted_at !== null,
      at: request.auth_deleted_at,
    },
    {
      key: 'data',
      label: 'Financial data deleted',
      done: request.completed_at !== null,
      at: request.completed_at,
    },
  ];
}
