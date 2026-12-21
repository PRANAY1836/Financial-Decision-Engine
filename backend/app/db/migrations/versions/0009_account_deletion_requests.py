"""Account deletion requests and the three-step deletion pipeline (Milestone 11).

ADR-0007 (roles, RLS, privilege separation), ADR-0009 (three-step account
deletion and purge), v1.3.1 Section 1.2 (migration-time role switch).

* ``app.account_deletion_requests`` (table 18 of 18), owned by
  ``fde_migrator``. ``user_id`` is an **opaque UUID without a foreign key**:
  the request must outlive the purge of ``app.user_profiles`` (a ``COMPLETED``
  row is the permanent record that the account was deleted, and keeps the
  lockout in force for a token that is still valid). At most one active
  (``PENDING_AUTH_DELETION``, ``AUTH_DELETED``, ``FAILED``) request per user.
* ``fde_rls_user`` gets ``SELECT, INSERT`` only (no ``UPDATE``, no
  ``DELETE``) through two fail-closed owner policies; the insert policy only
  admits a brand-new ``PENDING_AUTH_DELETION`` row. Every state change goes
  through the routines below.
* ``app.trg_guard_account_deletion_transition()`` (``BEFORE UPDATE``, owned by
  ``fde_migrator``, ``SECURITY INVOKER``, ``SET search_path = ''``) is the
  state machine. It raises SQLSTATE ``FDE04`` for any change to a
  ``COMPLETED`` row, for ``PENDING_AUTH_DELETION -> COMPLETED``,
  ``AUTH_DELETED -> FAILED``, ``FAILED -> AUTH_DELETED``,
  ``FAILED -> COMPLETED`` and every other transition not listed as allowed
  (``PENDING_AUTH_DELETION -> AUTH_DELETED | FAILED``,
  ``AUTH_DELETED -> COMPLETED``, ``FAILED -> PENDING_AUTH_DELETION``, and
  same-status updates of ``PENDING_AUTH_DELETION`` or ``AUTH_DELETED``), and
  for a change of ``id``, ``user_id`` or ``requested_at``.
* Four ``SECURITY DEFINER`` routines owned by ``fde_deletion_executor``
  (``SET search_path = ''``, ``EXECUTE`` revoked from ``PUBLIC``):
  ``claim_deletion_job``, ``record_auth_deletion_result`` and
  ``execute_user_purge`` (``EXECUTE`` for ``fde_deletion_worker`` only) and
  ``requeue_failed_deletion`` (``EXECUTE`` for ``fde_deletion_operator``
  only). Neither caller role has any privilege on any table.

Row-level security for the executor (no ``BYPASSRLS``: ``init-roles.sh``
refuses it on every role):

* ``app.account_deletion_requests``: ``SELECT, UPDATE`` through the policy
  ``account_deletion_requests_deletion_executor`` (``USING (true)``): a claim
  has to see every user's due request. ``fde_deletion_executor`` is
  ``NOLOGIN`` and only ever acts through the four routines.
* The 17 user-owned tables: ``SELECT, DELETE`` through one
  ``<table>_deletion_executor`` policy each, scoped to
  ``app.current_user_id`` exactly like the owner policies (fail closed).
  ``execute_user_purge`` sets ``app.current_user_id`` to the request's user
  (transaction-local) before deleting, so it can only ever reach that user's
  rows, and the deferred transfer validator (``FDE02``) checks the deletes in
  that same owner context.

Provisioning: ``GRANT CREATE ON SCHEMA app`` to the executor, ``SET LOCAL ROLE
fde_deletion_executor``, create the routines and grant ``EXECUTE`` as their
owner, ``RESET ROLE``, ``REVOKE CREATE``. The membership that permits the
role switch exists only while ``infra/postgres/run-migrations.sh`` runs
(``WITH ADMIN FALSE, INHERIT FALSE, SET TRUE``), which revokes and verifies it
afterwards; the downgrade needs it too, to drop the executor-owned routines.

Revision ID: 0009_account_deletion_requests
Revises: 0008_idempotency_and_audit_events
Create Date: 2026-12-21
"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0009_account_deletion_requests"
down_revision: str | None = "0008_idempotency_and_audit_events"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EXECUTOR = "fde_deletion_executor"
WORKER = "fde_deletion_worker"
OPERATOR = "fde_deletion_operator"
TABLE = "app.account_deletion_requests"
OWNER_PREDICATE = "user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid"
ACTIVE_STATUSES = "'PENDING_AUTH_DELETION', 'AUTH_DELETED', 'FAILED'"

# Every user-owned table, in the FK-safe order execute_user_purge deletes them.
PURGE_ORDER: tuple[str, ...] = (
    "csv_import_rows",
    "snapshot_transaction_decisions",
    "scheduled_occurrences",
    "recurring_rules",
    "planned_savings_allocations",
    "savings_goals",
    "budgets",
    "transactions",
    "transfers",
    "csv_import_batches",
    "balance_snapshots",
    "purchase_scenarios",
    "idempotency_keys",
    "audit_events",
    "categories",
    "accounts",
    "user_profiles",
)

ROUTINES: tuple[tuple[str, str, str], ...] = (
    ("claim_deletion_job", "integer", WORKER),
    ("record_auth_deletion_result", "uuid, uuid, integer, text", WORKER),
    ("execute_user_purge", "uuid, uuid", WORKER),
    ("requeue_failed_deletion", "uuid, text", OPERATOR),
)


def _create_table() -> None:
    op.execute(
        f"""
        CREATE TABLE {TABLE} (
            id                uuid         NOT NULL DEFAULT gen_random_uuid(),
            user_id           uuid         NOT NULL,
            status            varchar(32)  NOT NULL DEFAULT 'PENDING_AUTH_DELETION',
            requested_at      timestamptz  NOT NULL DEFAULT now(),
            auth_deleted_at   timestamptz,
            completed_at      timestamptz,
            failed_at         timestamptz,
            failure_stage     varchar(32),
            last_error        text,
            attempt_count     integer      NOT NULL DEFAULT 0,
            requeue_count     integer      NOT NULL DEFAULT 0,
            operator_reason   text,
            requeued_at       timestamptz,
            next_attempt_at   timestamptz  NOT NULL DEFAULT now(),
            lease_token       uuid,
            lease_expires_at  timestamptz,
            created_at        timestamptz  NOT NULL DEFAULT now(),
            updated_at        timestamptz  NOT NULL DEFAULT now(),
            CONSTRAINT pk_account_deletion_requests PRIMARY KEY (id),
            CONSTRAINT ck_account_deletion_requests_status CHECK (
                status IN ('PENDING_AUTH_DELETION', 'AUTH_DELETED', 'FAILED', 'COMPLETED')
            ),
            CONSTRAINT ck_account_deletion_requests_failure_stage CHECK (
                failure_stage IS NULL OR failure_stage IN ('AUTH_DELETE', 'DB_PURGE')
            ),
            CONSTRAINT ck_account_deletion_requests_attempt_count CHECK (attempt_count >= 0),
            CONSTRAINT ck_account_deletion_requests_requeue_count CHECK (
                requeue_count BETWEEN 0 AND 3
            ),
            CONSTRAINT ck_account_deletion_requests_failed_fields CHECK (
                (status = 'FAILED') = (failed_at IS NOT NULL AND failure_stage IS NOT NULL)
            ),
            CONSTRAINT ck_account_deletion_requests_auth_deleted_at CHECK (
                status NOT IN ('AUTH_DELETED', 'COMPLETED') OR auth_deleted_at IS NOT NULL
            ),
            CONSTRAINT ck_account_deletion_requests_completed_at CHECK (
                (status = 'COMPLETED') = (completed_at IS NOT NULL)
            ),
            CONSTRAINT ck_account_deletion_requests_lease CHECK (
                (lease_token IS NULL) = (lease_expires_at IS NULL)
            ),
            CONSTRAINT ck_account_deletion_requests_completed_unleased CHECK (
                status <> 'COMPLETED' OR lease_token IS NULL
            ),
            CONSTRAINT ck_account_deletion_requests_last_error_length CHECK (
                last_error IS NULL OR char_length(last_error) <= 500
            ),
            CONSTRAINT ck_account_deletion_requests_operator_reason CHECK (
                operator_reason IS NULL OR char_length(btrim(operator_reason)) BETWEEN 10 AND 500
            ),
            CONSTRAINT ck_account_deletion_requests_requeued CHECK (
                (requeue_count = 0) = (requeued_at IS NULL)
            )
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_account_deletion_requests_active_user "
        f"ON {TABLE} (user_id) WHERE status IN ({ACTIVE_STATUSES})"
    )
    op.execute(
        "CREATE INDEX ix_account_deletion_requests_user_id_requested_at "
        f"ON {TABLE} (user_id, requested_at DESC, id DESC)"
    )
    op.execute(
        "CREATE INDEX ix_account_deletion_requests_due "
        f"ON {TABLE} (next_attempt_at) "
        "WHERE status IN ('PENDING_AUTH_DELETION', 'AUTH_DELETED')"
    )


GUARD_FUNCTION_SQL = """
CREATE FUNCTION app.trg_guard_account_deletion_transition()
    RETURNS trigger
    LANGUAGE plpgsql
    SECURITY INVOKER
    SET search_path = ''
AS $$
BEGIN
    IF OLD.status = 'COMPLETED' THEN
        RAISE EXCEPTION USING ERRCODE = 'FDE04',
            MESSAGE = 'ACCOUNT_DELETION_INVALID_TRANSITION',
            DETAIL = 'a COMPLETED deletion request can never change';
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id OR NEW.user_id IS DISTINCT FROM OLD.user_id
            OR NEW.requested_at IS DISTINCT FROM OLD.requested_at THEN
        RAISE EXCEPTION USING ERRCODE = 'FDE04',
            MESSAGE = 'ACCOUNT_DELETION_INVALID_TRANSITION',
            DETAIL = 'id, user_id and requested_at are immutable';
    END IF;
    IF NOT (
        (OLD.status = NEW.status AND OLD.status IN ('PENDING_AUTH_DELETION', 'AUTH_DELETED'))
        OR (OLD.status = 'PENDING_AUTH_DELETION' AND NEW.status IN ('AUTH_DELETED', 'FAILED'))
        OR (OLD.status = 'AUTH_DELETED' AND NEW.status = 'COMPLETED')
        OR (OLD.status = 'FAILED' AND NEW.status = 'PENDING_AUTH_DELETION')
    ) THEN
        RAISE EXCEPTION USING ERRCODE = 'FDE04',
            MESSAGE = 'ACCOUNT_DELETION_INVALID_TRANSITION',
            DETAIL = pg_catalog.format('%s -> %s is not allowed', OLD.status, NEW.status);
    END IF;
    NEW.updated_at := pg_catalog.now();
    RETURN NEW;
END;
$$
"""


CLAIM_SQL = """
CREATE FUNCTION app.claim_deletion_job(p_worker_lease_seconds integer DEFAULT 60)
    RETURNS TABLE (
        job_id               uuid,
        job_user_id          uuid,
        job_status           varchar,
        job_lease_token      uuid,
        job_lease_expires_at timestamptz,
        job_attempt_count    integer
    )
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = ''
AS $$
DECLARE
    v_id uuid;
BEGIN
    IF p_worker_lease_seconds IS NULL OR p_worker_lease_seconds NOT BETWEEN 1 AND 3600 THEN
        RAISE EXCEPTION USING ERRCODE = 'FDE05', MESSAGE = 'DELETION_INVALID_LEASE',
            DETAIL = 'the lease must be 1 to 3600 seconds';
    END IF;

    SELECT r.id INTO v_id
    FROM app.account_deletion_requests AS r
    WHERE r.status IN ('PENDING_AUTH_DELETION', 'AUTH_DELETED')
      AND r.next_attempt_at <= pg_catalog.now()
      AND (r.lease_expires_at IS NULL OR r.lease_expires_at <= pg_catalog.now())
    ORDER BY r.next_attempt_at, r.requested_at, r.id
    LIMIT 1
    FOR UPDATE SKIP LOCKED;

    IF v_id IS NULL THEN
        RETURN;
    END IF;

    RETURN QUERY
    UPDATE app.account_deletion_requests AS r
       SET lease_token = pg_catalog.gen_random_uuid(),
           lease_expires_at = pg_catalog.now()
               + pg_catalog.make_interval(secs => p_worker_lease_seconds),
           attempt_count = r.attempt_count + 1
     WHERE r.id = v_id
    RETURNING r.id, r.user_id, r.status, r.lease_token, r.lease_expires_at, r.attempt_count;
END;
$$
"""


# A short, printable, single-line summary; anything that looks like a bearer
# token, a JWT or an API key is redacted before it is stored.
SANITIZE_SQL = """
CREATE FUNCTION app.sanitize_deletion_error(p_summary text)
    RETURNS text
    LANGUAGE sql
    IMMUTABLE
    SECURITY INVOKER
    SET search_path = ''
RETURN pg_catalog.left(
    pg_catalog.regexp_replace(
        pg_catalog.regexp_replace(
            pg_catalog.regexp_replace(
                p_summary,
                '(bearer|apikey|api_key|authorization|password|secret|token)\\S*[\\s:=]*\\S+',
                '\\1 [redacted]', 'gi'),
            'eyJ[A-Za-z0-9_-]+(\\.[A-Za-z0-9_-]+)*', '[redacted]', 'g'),
        '[^[:print:]]+', ' ', 'g'),
    200)
"""


RECORD_AUTH_SQL = """
CREATE FUNCTION app.record_auth_deletion_result(
    p_request_id    uuid,
    p_lease_token   uuid,
    p_http_status   integer,
    p_error_summary text DEFAULT NULL
)
    RETURNS varchar
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = ''
AS $$
DECLARE
    v_row app.account_deletion_requests%ROWTYPE;
BEGIN
    SELECT r.* INTO v_row
    FROM app.account_deletion_requests AS r
    WHERE r.id = p_request_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'FDE05', MESSAGE = 'DELETION_REQUEST_NOT_FOUND';
    END IF;
    IF v_row.status <> 'PENDING_AUTH_DELETION' THEN
        RAISE EXCEPTION USING ERRCODE = 'FDE05', MESSAGE = 'DELETION_WRONG_STATUS',
            DETAIL = pg_catalog.format('expected PENDING_AUTH_DELETION, found %s', v_row.status);
    END IF;
    IF p_lease_token IS NULL OR v_row.lease_token IS DISTINCT FROM p_lease_token
            OR v_row.lease_expires_at <= pg_catalog.now() THEN
        RAISE EXCEPTION USING ERRCODE = 'FDE05', MESSAGE = 'DELETION_LEASE_NOT_HELD';
    END IF;

    IF p_http_status IN (200, 204, 404) THEN
        UPDATE app.account_deletion_requests AS r
           SET status = 'AUTH_DELETED',
               auth_deleted_at = pg_catalog.now(),
               lease_token = NULL,
               lease_expires_at = NULL,
               last_error = NULL,
               next_attempt_at = pg_catalog.now()
         WHERE r.id = p_request_id;
        RETURN 'AUTH_DELETED';
    END IF;

    UPDATE app.account_deletion_requests AS r
       SET status = 'FAILED',
           failed_at = pg_catalog.now(),
           failure_stage = 'AUTH_DELETE',
           last_error = app.sanitize_deletion_error(
               pg_catalog.format('auth delete returned HTTP %s',
                                 COALESCE(p_http_status::text, 'none'))
               || COALESCE(': ' || p_error_summary, '')),
           lease_token = NULL,
           lease_expires_at = NULL
     WHERE r.id = p_request_id;
    RETURN 'FAILED';
END;
$$
"""


def _purge_statements() -> str:
    return "\n".join(
        f"        DELETE FROM app.{table} WHERE user_id = v_row.user_id;"  # noqa: S608
        for table in PURGE_ORDER  # fixed table names, no input
    )


PURGE_TEMPLATE = """
CREATE FUNCTION app.execute_user_purge(p_request_id uuid, p_lease_token uuid)
    RETURNS boolean
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = ''
AS $$
DECLARE
    v_row   app.account_deletion_requests%ROWTYPE;
    v_state text;
    v_done  boolean;
BEGIN
    SELECT r.* INTO v_row
    FROM app.account_deletion_requests AS r
    WHERE r.id = p_request_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'FDE05', MESSAGE = 'DELETION_REQUEST_NOT_FOUND';
    END IF;
    IF v_row.status <> 'AUTH_DELETED' THEN
        RAISE EXCEPTION USING ERRCODE = 'FDE05', MESSAGE = 'DELETION_WRONG_STATUS',
            DETAIL = pg_catalog.format('expected AUTH_DELETED, found %s', v_row.status);
    END IF;
    IF p_lease_token IS NULL OR v_row.lease_token IS DISTINCT FROM p_lease_token
            OR v_row.lease_expires_at <= pg_catalog.now() THEN
        RAISE EXCEPTION USING ERRCODE = 'FDE05', MESSAGE = 'DELETION_LEASE_NOT_HELD';
    END IF;

    -- Owner context: the executor's policies (and the deferred transfer
    -- validator) only ever see this user's rows.
    PERFORM pg_catalog.set_config('app.current_user_id', v_row.user_id::text, true);

    BEGIN
__PURGE_STATEMENTS__
        -- Run the deferred transfer validator (FDE02) now, inside this block,
        -- so a failure rolls back the purge here instead of at COMMIT.
        SET CONSTRAINTS ALL IMMEDIATE;
        SET CONSTRAINTS ALL DEFERRED;

        UPDATE app.account_deletion_requests AS r
           SET status = 'COMPLETED',
               completed_at = pg_catalog.now(),
               lease_token = NULL,
               lease_expires_at = NULL,
               last_error = NULL
         WHERE r.id = p_request_id;
        v_done := true;
    EXCEPTION WHEN OTHERS THEN
        -- Everything in the block is rolled back. The request stays
        -- AUTH_DELETED (never FAILED) and is retried directly at Step 3.
        GET STACKED DIAGNOSTICS v_state = RETURNED_SQLSTATE;
        SET CONSTRAINTS ALL DEFERRED;
        UPDATE app.account_deletion_requests AS r
           SET last_error = pg_catalog.format('database purge failed (SQLSTATE %s)', v_state),
               lease_token = NULL,
               lease_expires_at = NULL,
               next_attempt_at = pg_catalog.now() + pg_catalog.make_interval(
                   mins => pg_catalog.power(2, LEAST(v_row.attempt_count, 6))::integer)
         WHERE r.id = p_request_id;
        v_done := false;
    END;

    PERFORM pg_catalog.set_config('app.current_user_id', '', true);
    RETURN v_done;
END;
$$
"""
PURGE_SQL = PURGE_TEMPLATE.replace("__PURGE_STATEMENTS__", _purge_statements())


REQUEUE_SQL = """
CREATE FUNCTION app.requeue_failed_deletion(p_request_id uuid, p_operator_reason text)
    RETURNS varchar
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = ''
AS $$
DECLARE
    v_row app.account_deletion_requests%ROWTYPE;
BEGIN
    SELECT r.* INTO v_row
    FROM app.account_deletion_requests AS r
    WHERE r.id = p_request_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'FDE05', MESSAGE = 'DELETION_REQUEST_NOT_FOUND';
    END IF;
    IF v_row.status <> 'FAILED' THEN
        RAISE EXCEPTION USING ERRCODE = 'FDE05', MESSAGE = 'DELETION_WRONG_STATUS',
            DETAIL = pg_catalog.format('expected FAILED, found %s', v_row.status);
    END IF;
    IF p_operator_reason IS NULL OR pg_catalog.char_length(pg_catalog.btrim(p_operator_reason)) < 10
            OR pg_catalog.char_length(pg_catalog.btrim(p_operator_reason)) > 500 THEN
        RAISE EXCEPTION USING ERRCODE = 'FDE05', MESSAGE = 'DELETION_REASON_INVALID',
            DETAIL = 'the operator reason must be 10 to 500 characters';
    END IF;
    IF v_row.requeue_count >= 3 THEN
        RAISE EXCEPTION USING ERRCODE = 'FDE05', MESSAGE = 'DELETION_REQUEUE_LIMIT',
            DETAIL = 'a request can be requeued at most 3 times';
    END IF;
    IF v_row.failed_at > pg_catalog.now() - pg_catalog.make_interval(mins => 5) THEN
        RAISE EXCEPTION USING ERRCODE = 'FDE05', MESSAGE = 'DELETION_REQUEUE_TOO_SOON',
            DETAIL = 'wait 5 minutes after the failure before requeueing';
    END IF;

    UPDATE app.account_deletion_requests AS r
       SET status = 'PENDING_AUTH_DELETION',
           requeue_count = r.requeue_count + 1,
           operator_reason = pg_catalog.btrim(p_operator_reason),
           requeued_at = pg_catalog.now(),
           failed_at = NULL,
           failure_stage = NULL,
           last_error = NULL,
           lease_token = NULL,
           lease_expires_at = NULL,
           next_attempt_at = pg_catalog.now()
     WHERE r.id = p_request_id;
    RETURN 'PENDING_AUTH_DELETION';
END;
$$
"""


VERIFY_SQL = """
DO $verify$
DECLARE
    v_bad text;
BEGIN
    SELECT pg_catalog.string_agg(p.proname, ', ') INTO v_bad
    FROM pg_catalog.pg_proc p
    JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
    WHERE n.nspname = 'app'
      AND p.proname IN ('claim_deletion_job', 'record_auth_deletion_result',
                        'execute_user_purge', 'requeue_failed_deletion')
      AND (pg_catalog.pg_get_userbyid(p.proowner) <> 'fde_deletion_executor'
           OR NOT p.prosecdef
           OR p.proconfig IS DISTINCT FROM ARRAY['search_path=""']);
    IF v_bad IS NOT NULL THEN
        RAISE EXCEPTION 'verification failed: deletion routines misconfigured: %', v_bad;
    END IF;
    IF pg_catalog.has_function_privilege('fde_deletion_worker',
            'app.requeue_failed_deletion(uuid, text)', 'EXECUTE')
       OR pg_catalog.has_function_privilege('fde_deletion_operator',
            'app.claim_deletion_job(integer)', 'EXECUTE')
       OR pg_catalog.has_function_privilege('fde_deletion_operator',
            'app.record_auth_deletion_result(uuid, uuid, integer, text)', 'EXECUTE')
       OR pg_catalog.has_function_privilege('fde_deletion_operator',
            'app.execute_user_purge(uuid, uuid)', 'EXECUTE') THEN
        RAISE EXCEPTION 'verification failed: worker/operator privilege separation broken';
    END IF;
    IF pg_catalog.has_schema_privilege('fde_deletion_executor', 'app', 'CREATE') THEN
        RAISE EXCEPTION 'verification failed: fde_deletion_executor still has CREATE on app';
    END IF;
END
$verify$
"""


def upgrade() -> None:
    _create_table()
    op.execute(GUARD_FUNCTION_SQL)
    op.execute("REVOKE ALL ON FUNCTION app.trg_guard_account_deletion_transition() FROM PUBLIC")
    op.execute(
        f"""
        CREATE TRIGGER trg_account_deletion_requests_guard_transition
            BEFORE UPDATE ON {TABLE}
            FOR EACH ROW
            EXECUTE FUNCTION app.trg_guard_account_deletion_transition()
        """
    )
    op.execute(SANITIZE_SQL)
    op.execute("REVOKE ALL ON FUNCTION app.sanitize_deletion_error(text) FROM PUBLIC")

    # Table privileges and RLS.
    op.execute(f"REVOKE ALL ON {TABLE} FROM PUBLIC, anon, authenticated")
    op.execute(f"GRANT SELECT, INSERT ON {TABLE} TO fde_rls_user")
    op.execute(f"GRANT SELECT, UPDATE ON {TABLE} TO {EXECUTOR}")
    op.execute(f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"""
        CREATE POLICY account_deletion_requests_owner_read ON {TABLE}
            AS PERMISSIVE FOR SELECT TO fde_rls_user
            USING ({OWNER_PREDICATE})
        """
    )
    op.execute(
        f"""
        CREATE POLICY account_deletion_requests_owner_insert ON {TABLE}
            AS PERMISSIVE FOR INSERT TO fde_rls_user
            WITH CHECK (
                {OWNER_PREDICATE}
                AND status = 'PENDING_AUTH_DELETION'
                AND auth_deleted_at IS NULL AND completed_at IS NULL AND failed_at IS NULL
                AND failure_stage IS NULL AND last_error IS NULL
                AND attempt_count = 0 AND requeue_count = 0
                AND operator_reason IS NULL AND requeued_at IS NULL
                AND lease_token IS NULL AND lease_expires_at IS NULL
            )
        """
    )
    op.execute(
        f"""
        CREATE POLICY account_deletion_requests_deletion_executor ON {TABLE}
            AS PERMISSIVE FOR ALL TO {EXECUTOR}
            USING (true) WITH CHECK (true)
        """
    )

    # The executor may read and delete a user's rows only in that user's context.
    for table in PURGE_ORDER:
        op.execute(f"GRANT SELECT, DELETE ON app.{table} TO {EXECUTOR}")
        op.execute(
            f"""
            CREATE POLICY {table}_deletion_executor ON app.{table}
                AS PERMISSIVE FOR ALL TO {EXECUTOR}
                USING ({OWNER_PREDICATE}) WITH CHECK ({OWNER_PREDICATE})
            """
        )

    # The executor-owned routines (v1.3.1 Section 1.2).
    op.execute(f"GRANT CREATE ON SCHEMA app TO {EXECUTOR}")
    op.execute(f"GRANT EXECUTE ON FUNCTION app.sanitize_deletion_error(text) TO {EXECUTOR}")
    op.execute(f"SET LOCAL ROLE {EXECUTOR}")
    for sql in (CLAIM_SQL, RECORD_AUTH_SQL, PURGE_SQL, REQUEUE_SQL):
        op.execute(sql)
    for name, args, caller in ROUTINES:
        op.execute(f"REVOKE ALL ON FUNCTION app.{name}({args}) FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION app.{name}({args}) TO {caller}")
    op.execute("RESET ROLE")
    op.execute(f"REVOKE CREATE ON SCHEMA app FROM {EXECUTOR}")

    op.execute(VERIFY_SQL)


def downgrade() -> None:
    exists = (
        op.get_bind()
        .execute(
            text(
                "SELECT count(*) FROM pg_catalog.pg_proc p "
                "JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace "
                "WHERE n.nspname = 'app' AND p.proname IN ('claim_deletion_job', "
                "'record_auth_deletion_result', 'execute_user_purge', 'requeue_failed_deletion')"
            )
        )
        .scalar_one()
    )
    if exists:
        # Only the owner may drop them (needs the wrapper's temporary membership).
        op.execute(f"SET LOCAL ROLE {EXECUTOR}")
        for name, args, _ in reversed(ROUTINES):
            op.execute(f"DROP FUNCTION IF EXISTS app.{name}({args})")
        op.execute("RESET ROLE")

    for table in reversed(PURGE_ORDER):
        op.execute(f"DROP POLICY IF EXISTS {table}_deletion_executor ON app.{table}")
        op.execute(f"REVOKE ALL ON app.{table} FROM {EXECUTOR}")

    op.execute(f"DROP TABLE IF EXISTS {TABLE}")
    op.execute("DROP FUNCTION IF EXISTS app.trg_guard_account_deletion_transition()")
    op.execute("DROP FUNCTION IF EXISTS app.sanitize_deletion_error(text)")
