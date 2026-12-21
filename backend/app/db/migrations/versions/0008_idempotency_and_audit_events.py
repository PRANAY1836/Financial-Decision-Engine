"""Idempotency keys and append-only audit events (Milestone 10).

ADR-0007 (tenant isolation and roles), ADR-0009 (fenced two-transaction
idempotency and append-only auditability).

* ``app.idempotency_keys`` (table 16 of 18) holds one claim per
  ``(user_id, method, route_template, idempotency_key)``. A request claims its
  key in a committed transaction (T1), then performs the business write and
  completes the claim in a second transaction (T2) whose completion is fenced
  on the ``claim_token`` it received in T1.
* ``app.trg_guard_idempotency_key_update()`` (``BEFORE UPDATE``) enforces the
  fence in the database as well (SQLSTATE ``FDE03``):

  - a ``COMPLETED`` row cannot be changed while it is unexpired
    (``OLD.expires_at > now()``), so a stored response can never be
    overwritten;
  - an ``IN_PROGRESS -> COMPLETED`` transition must keep the ``claim_token``
    it was claimed with.

  It is owned by ``fde_migrator`` (no role switch), ``SECURITY INVOKER`` with
  ``SET search_path = ''``, reads only ``OLD``/``NEW`` and ``now()``, and
  ``EXECUTE`` is revoked from ``PUBLIC``.
* ``app.audit_events`` (table 17 of 18) is append-only: ``fde_rls_user`` gets
  ``SELECT, INSERT`` only, so the application can never change or remove an
  event. ``fde_rls_user`` gets ``SELECT, INSERT, UPDATE`` and never ``DELETE``
  on ``app.idempotency_keys``.
* Both tables live in ``app``, are owned by ``fde_migrator``, have no
  privileges for ``PUBLIC``/``anon``/``authenticated`` and have ENABLE + FORCE
  row-level security with the same fail-closed owner policy as Milestones 2-8.
* As in every earlier revision, the FK references
  ``app.user_profiles (user_id)``, the profile key. Every identifier stays
  within PostgreSQL's 63-byte limit.

This revision needs no temporary membership, but it still runs through
``infra/postgres/run-migrations.sh`` like every other revision.

Revision ID: 0008_idempotency_and_audit_events
Revises: 0007_purchase_scenarios
Create Date: 2026-12-21
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0008_idempotency_and_audit_events"
down_revision: str | None = "0007_purchase_scenarios"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

POLICY_PREDICATE = "user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid"

# table -> privileges for fde_rls_user (never DELETE; audit events never UPDATE)
TABLES: dict[str, str] = {
    "idempotency_keys": "SELECT, INSERT, UPDATE",
    "audit_events": "SELECT, INSERT",
}

FENCE_SQLSTATE = "FDE03"


def _secure(table: str, privileges: str) -> None:
    op.execute(f"REVOKE ALL ON app.{table} FROM PUBLIC, anon, authenticated")
    op.execute(f"GRANT {privileges} ON app.{table} TO fde_rls_user")
    op.execute(f"ALTER TABLE app.{table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE app.{table} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"""
        CREATE POLICY {table}_owner_isolation ON app.{table}
            AS PERMISSIVE
            FOR ALL
            TO fde_rls_user
            USING ({POLICY_PREDICATE})
            WITH CHECK ({POLICY_PREDICATE})
        """
    )


def _create_idempotency_keys() -> None:
    op.execute(
        """
        CREATE TABLE app.idempotency_keys (
            id               uuid         NOT NULL DEFAULT gen_random_uuid(),
            user_id          uuid         NOT NULL,
            method           varchar(10)  NOT NULL,
            route_template   varchar(160) NOT NULL,
            idempotency_key  varchar(128) NOT NULL,
            request_hash     char(64)     NOT NULL,
            claim_token      uuid         NOT NULL,
            status           varchar(20)  NOT NULL DEFAULT 'IN_PROGRESS',
            locked_until     timestamptz  NOT NULL,
            expires_at       timestamptz  NOT NULL,
            response_status  integer,
            response_body    jsonb,
            completed_at     timestamptz,
            created_at       timestamptz  NOT NULL DEFAULT now(),
            updated_at       timestamptz  NOT NULL DEFAULT now(),
            CONSTRAINT pk_idempotency_keys PRIMARY KEY (id),
            CONSTRAINT fk_idempotency_keys_user_id_user_profiles
                FOREIGN KEY (user_id) REFERENCES app.user_profiles (user_id),
            CONSTRAINT uq_idempotency_keys_user_method_route_key
                UNIQUE (user_id, method, route_template, idempotency_key),
            CONSTRAINT ck_idempotency_keys_method
                CHECK (method IN ('POST', 'PUT', 'PATCH')),
            CONSTRAINT ck_idempotency_keys_route_template_not_blank
                CHECK (btrim(route_template) <> ''),
            CONSTRAINT ck_idempotency_keys_idempotency_key_not_blank
                CHECK (btrim(idempotency_key) <> ''),
            CONSTRAINT ck_idempotency_keys_request_hash_hex
                CHECK (request_hash ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_idempotency_keys_status
                CHECK (status IN ('IN_PROGRESS', 'COMPLETED')),
            CONSTRAINT ck_idempotency_keys_response_status_range
                CHECK (response_status IS NULL OR response_status BETWEEN 200 AND 599),
            CONSTRAINT ck_idempotency_keys_status_response
                CHECK (
                    (status = 'IN_PROGRESS' AND response_status IS NULL
                        AND response_body IS NULL AND completed_at IS NULL)
                    OR (status = 'COMPLETED' AND response_status IS NOT NULL
                        AND completed_at IS NOT NULL)
                ),
            CONSTRAINT ck_idempotency_keys_expires_after_created
                CHECK (expires_at > created_at)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_idempotency_keys_user_id_expires_at "
        "ON app.idempotency_keys (user_id, expires_at)"
    )
    op.execute(
        f"""
        CREATE FUNCTION app.trg_guard_idempotency_key_update()
            RETURNS trigger
            LANGUAGE plpgsql
            SECURITY INVOKER
            SET search_path = ''
        AS $$
        BEGIN
            IF OLD.status = 'COMPLETED' AND OLD.expires_at > pg_catalog.now() THEN
                RAISE EXCEPTION 'idempotency key % is completed and unexpired', OLD.id
                    USING ERRCODE = '{FENCE_SQLSTATE}';
            END IF;
            IF OLD.status = 'IN_PROGRESS' AND NEW.status = 'COMPLETED'
                    AND NEW.claim_token IS DISTINCT FROM OLD.claim_token THEN
                RAISE EXCEPTION 'idempotency key % completed with a different claim token', OLD.id
                    USING ERRCODE = '{FENCE_SQLSTATE}';
            END IF;
            RETURN NEW;
        END;
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION app.trg_guard_idempotency_key_update() FROM PUBLIC")
    op.execute(
        """
        CREATE TRIGGER trg_idempotency_keys_guard_update
            BEFORE UPDATE ON app.idempotency_keys
            FOR EACH ROW
            EXECUTE FUNCTION app.trg_guard_idempotency_key_update()
        """
    )


def _create_audit_events() -> None:
    op.execute(
        """
        CREATE TABLE app.audit_events (
            id               uuid         NOT NULL DEFAULT gen_random_uuid(),
            user_id          uuid         NOT NULL,
            event_type       varchar(80)  NOT NULL,
            entity_type      varchar(64)  NOT NULL,
            entity_id        uuid,
            request_id       varchar(64),
            idempotency_key  varchar(128),
            metadata         jsonb        NOT NULL DEFAULT '{}'::jsonb,
            created_at       timestamptz  NOT NULL DEFAULT now(),
            CONSTRAINT pk_audit_events PRIMARY KEY (id),
            CONSTRAINT fk_audit_events_user_id_user_profiles
                FOREIGN KEY (user_id) REFERENCES app.user_profiles (user_id),
            CONSTRAINT ck_audit_events_event_type_not_blank
                CHECK (btrim(event_type) <> ''),
            CONSTRAINT ck_audit_events_entity_type_not_blank
                CHECK (btrim(entity_type) <> ''),
            CONSTRAINT ck_audit_events_metadata_object
                CHECK (jsonb_typeof(metadata) = 'object')
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_audit_events_user_id_created_at "
        "ON app.audit_events (user_id, created_at DESC, id DESC)"
    )
    op.execute(
        "CREATE INDEX ix_audit_events_user_id_event_type_created_at "
        "ON app.audit_events (user_id, event_type, created_at DESC)"
    )


def upgrade() -> None:
    _create_idempotency_keys()
    _create_audit_events()
    for table, privileges in TABLES.items():
        _secure(table, privileges)


def downgrade() -> None:
    for table in reversed(TABLES):
        op.execute(f"DROP POLICY IF EXISTS {table}_owner_isolation ON app.{table}")
    op.execute("DROP TABLE IF EXISTS app.audit_events")
    op.execute("DROP TRIGGER IF EXISTS trg_idempotency_keys_guard_update ON app.idempotency_keys")
    op.execute("DROP TABLE IF EXISTS app.idempotency_keys")
    op.execute("DROP FUNCTION IF EXISTS app.trg_guard_idempotency_key_update()")
