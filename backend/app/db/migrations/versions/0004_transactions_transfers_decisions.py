"""Transactions, transfers, snapshot decisions and the deferred transfer validator (Milestone 4).

ADR-0001 (snapshot decisions), ADR-0006 (DB-enforced transfers), ADR-0007
(tenant isolation, composite FKs), ADR-0009 (soft voiding), v1.3.1 Section 1.2
(migration-time role switching for ``fde_integrity_validator``).

* Every table lives in ``app``, is owned by ``fde_migrator``, has no privileges
  for ``PUBLIC``/``anon``/``authenticated`` and has ENABLE + FORCE row-level
  security with the same fail-closed ``fde_rls_user`` policy as Milestone 3.
* ``fde_rls_user`` gets SELECT, INSERT, UPDATE on all three tables and never
  DELETE: transactions and transfers are voided, never hard-deleted.
* ``app.trg_verify_transfer_balance()`` is created *as* ``fde_integrity_validator``
  (``SET LOCAL ROLE``), so that role owns it. It is ``SECURITY DEFINER`` with
  ``SET search_path = ''`` and reads ``app.transfers``/``app.transactions``
  through a SELECT-only grant plus its own fail-closed RLS SELECT policy.
* The function is attached as ``DEFERRABLE INITIALLY DEFERRED`` constraint
  triggers, so a transfer and its two legs are checked once, at COMMIT
  (SQLSTATE ``FDE02`` TRANSFER_INTEGRITY_VIOLATION on any mismatch).

Privilege hygiene (all inside this revision's transaction):

1. ``GRANT CREATE ON SCHEMA app TO fde_integrity_validator`` (temporary).
2. ``SET LOCAL ROLE fde_integrity_validator``; create the function; while still
   in that role ``REVOKE ALL ... FROM PUBLIC`` and a temporary
   ``GRANT EXECUTE ... TO fde_migrator`` (PostgreSQL requires EXECUTE on the
   function to run CREATE TRIGGER); ``RESET ROLE``.
3. ``REVOKE CREATE ON SCHEMA app FROM fde_integrity_validator``.
4. SELECT grants + RLS SELECT policies for the validator; constraint triggers.
5. ``SET LOCAL ROLE fde_integrity_validator``; ``REVOKE EXECUTE ... FROM
   fde_migrator``; ``RESET ROLE``. A fail-closed check then proves no grant is
   left behind.

The membership that lets ``fde_migrator`` run ``SET LOCAL ROLE
fde_integrity_validator`` (``WITH INHERIT FALSE, SET TRUE``) exists only while
``infra/postgres/run-migrations.sh`` runs this revision (upgrade *and*
downgrade, which must drop the validator-owned function).

Revision ID: 0004_transactions_transfers_decisions
Revises: 0003_accounts_categories_snapshots
Create Date: 2026-12-14
"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0004_transactions_transfers_decisions"
down_revision: str | None = "0003_accounts_categories_snapshots"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

POLICY_PREDICATE = "user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid"
VALIDATOR = "fde_integrity_validator"
FUNCTION = "app.trg_verify_transfer_balance()"

# (table, privileges granted to fde_rls_user); never DELETE.
TABLE_GRANTS = (
    ("transfers", "SELECT, INSERT, UPDATE"),
    ("transactions", "SELECT, INSERT, UPDATE"),
    ("snapshot_transaction_decisions", "SELECT, INSERT, UPDATE"),
)
# Tables the deferred validator reads (SELECT only, own RLS SELECT policy).
VALIDATED_TABLES = ("transfers", "transactions")
# (trigger, table): one deferred constraint trigger per table.
CONSTRAINT_TRIGGERS = (
    ("transfers_verify_transfer_balance", "transfers"),
    ("transactions_verify_transfer_balance", "transactions"),
)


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


def _create_tables() -> None:
    op.execute(
        """
        CREATE TABLE app.transfers (
            id               uuid          NOT NULL DEFAULT gen_random_uuid(),
            user_id          uuid          NOT NULL,
            from_account_id  uuid          NOT NULL,
            to_account_id    uuid          NOT NULL,
            amount_inr       numeric(14,2) NOT NULL,
            transfer_date    date          NOT NULL,
            transfer_time_at timestamptz,
            note             varchar(280),
            status           varchar(20)   NOT NULL DEFAULT 'POSTED',
            voided_at        timestamptz,
            created_at       timestamptz   NOT NULL DEFAULT now(),
            updated_at       timestamptz   NOT NULL DEFAULT now(),
            CONSTRAINT pk_transfers PRIMARY KEY (id),
            CONSTRAINT uq_transfers_user_id_id UNIQUE (user_id, id),
            CONSTRAINT fk_transfers_user_id_user_profiles
                FOREIGN KEY (user_id) REFERENCES app.user_profiles (user_id),
            CONSTRAINT fk_transfers_user_id_from_account_id_accounts
                FOREIGN KEY (user_id, from_account_id) REFERENCES app.accounts (user_id, id),
            CONSTRAINT fk_transfers_user_id_to_account_id_accounts
                FOREIGN KEY (user_id, to_account_id) REFERENCES app.accounts (user_id, id),
            CONSTRAINT ck_transfers_amount_inr_positive CHECK (amount_inr > 0),
            CONSTRAINT ck_transfers_distinct_accounts CHECK (from_account_id <> to_account_id),
            CONSTRAINT ck_transfers_status CHECK (status IN ('POSTED', 'VOIDED')),
            CONSTRAINT ck_transfers_voided_at_status
                CHECK (
                    (status = 'VOIDED' AND voided_at IS NOT NULL)
                    OR (status <> 'VOIDED' AND voided_at IS NULL)
                )
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_transfers_user_id_transfer_date ON app.transfers "
        "(user_id, transfer_date DESC, created_at DESC, id DESC)"
    )

    op.execute(
        """
        CREATE TABLE app.transactions (
            id                uuid          NOT NULL DEFAULT gen_random_uuid(),
            user_id           uuid          NOT NULL,
            account_id        uuid          NOT NULL,
            category_id       uuid,
            transfer_id       uuid,
            txn_type          varchar(20)   NOT NULL,
            direction         varchar(10)   NOT NULL,
            amount_inr        numeric(14,2) NOT NULL,
            txn_date          date          NOT NULL,
            txn_time_at       timestamptz,
            merchant_or_title varchar(160)  NOT NULL,
            note              varchar(280),
            status            varchar(20)   NOT NULL DEFAULT 'POSTED',
            voided_at         timestamptz,
            void_reason       varchar(200),
            created_at        timestamptz   NOT NULL DEFAULT now(),
            updated_at        timestamptz   NOT NULL DEFAULT now(),
            CONSTRAINT pk_transactions PRIMARY KEY (id),
            CONSTRAINT uq_transactions_user_id_id UNIQUE (user_id, id),
            CONSTRAINT uq_transactions_user_id_account_id_id UNIQUE (user_id, account_id, id),
            CONSTRAINT fk_transactions_user_id_account_id_accounts
                FOREIGN KEY (user_id, account_id) REFERENCES app.accounts (user_id, id),
            -- PostgreSQL 15+ column list: deleting a category clears only
            -- category_id; user_id (NOT NULL, shared by the other FKs) stays.
            CONSTRAINT fk_transactions_user_id_category_id_categories
                FOREIGN KEY (user_id, category_id) REFERENCES app.categories (user_id, id)
                ON DELETE SET NULL (category_id),
            CONSTRAINT fk_transactions_user_id_transfer_id_transfers
                FOREIGN KEY (user_id, transfer_id) REFERENCES app.transfers (user_id, id),
            CONSTRAINT ck_transactions_txn_type
                CHECK (txn_type IN ('EXPENSE', 'INCOME', 'REFUND', 'TRANSFER_OUT', 'TRANSFER_IN')),
            CONSTRAINT ck_transactions_direction CHECK (direction IN ('DEBIT', 'CREDIT')),
            CONSTRAINT ck_transactions_txn_type_direction
                CHECK (
                    (txn_type IN ('EXPENSE', 'TRANSFER_OUT') AND direction = 'DEBIT')
                    OR (txn_type IN ('INCOME', 'REFUND', 'TRANSFER_IN') AND direction = 'CREDIT')
                ),
            CONSTRAINT ck_transactions_transfer_link
                CHECK (
                    (txn_type IN ('TRANSFER_OUT', 'TRANSFER_IN')
                        AND transfer_id IS NOT NULL AND category_id IS NULL)
                    OR (txn_type NOT IN ('TRANSFER_OUT', 'TRANSFER_IN') AND transfer_id IS NULL)
                ),
            CONSTRAINT ck_transactions_amount_inr_positive CHECK (amount_inr > 0),
            CONSTRAINT ck_transactions_status CHECK (status IN ('POSTED', 'PENDING', 'VOIDED')),
            CONSTRAINT ck_transactions_transfer_status
                CHECK (transfer_id IS NULL OR status IN ('POSTED', 'VOIDED')),
            CONSTRAINT ck_transactions_voided_at_status
                CHECK (
                    (status = 'VOIDED' AND voided_at IS NOT NULL)
                    OR (status <> 'VOIDED' AND voided_at IS NULL)
                ),
            CONSTRAINT ck_transactions_void_reason_status
                CHECK (void_reason IS NULL OR status = 'VOIDED')
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_transactions_user_id_transfer_id_txn_type "
        "ON app.transactions (user_id, transfer_id, txn_type) WHERE transfer_id IS NOT NULL"
    )
    op.execute(
        "CREATE INDEX ix_transactions_user_id_account_id_txn_date ON app.transactions "
        "(user_id, account_id, txn_date DESC, created_at DESC, id DESC)"
    )

    op.execute(
        """
        CREATE TABLE app.snapshot_transaction_decisions (
            id             uuid         NOT NULL DEFAULT gen_random_uuid(),
            user_id        uuid         NOT NULL,
            account_id     uuid         NOT NULL,
            snapshot_id    uuid         NOT NULL,
            transaction_id uuid         NOT NULL,
            decision       varchar(30)  NOT NULL,
            reason         varchar(200),
            created_at     timestamptz  NOT NULL DEFAULT now(),
            updated_at     timestamptz  NOT NULL DEFAULT now(),
            CONSTRAINT pk_snapshot_transaction_decisions PRIMARY KEY (id),
            CONSTRAINT uq_snapshot_transaction_decisions_user_id_id UNIQUE (user_id, id),
            CONSTRAINT uq_snapshot_transaction_decisions_snapshot_transaction
                UNIQUE (user_id, snapshot_id, transaction_id),
            -- Account-aware composite FKs: the snapshot and the transaction must
            -- both belong to the same user AND the same account.
            CONSTRAINT fk_snapshot_transaction_decisions_user_id_balance_snapshots
                FOREIGN KEY (user_id, account_id, snapshot_id)
                REFERENCES app.balance_snapshots (user_id, account_id, id),
            CONSTRAINT fk_snapshot_transaction_decisions_user_id_transactions
                FOREIGN KEY (user_id, account_id, transaction_id)
                REFERENCES app.transactions (user_id, account_id, id),
            CONSTRAINT ck_snapshot_transaction_decisions_decision
                CHECK (decision IN ('INCLUDED_IN_SNAPSHOT', 'EXCLUDED_FROM_SNAPSHOT'))
        )
        """
    )


# Runs as fde_integrity_validator (SECURITY DEFINER), with RLS applied to its
# reads. It verifies only the transfers touched by the triggering row, and only
# inside the owning user's RLS context: any other context fails closed with
# FDE02, because the validator could not see the rows it has to check.
VALIDATOR_FUNCTION_SQL = r"""
CREATE FUNCTION app.trg_verify_transfer_balance()
    RETURNS trigger
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = ''
AS $$
DECLARE
    v_context  uuid := NULLIF(pg_catalog.current_setting('app.current_user_id', true), '')::uuid;
    v_users    uuid[] := ARRAY[]::uuid[];
    v_ids      uuid[] := ARRAY[]::uuid[];
    v_idx      integer;
    v_transfer app.transfers%ROWTYPE;
    v_legs     integer;
    v_out_ok   integer;
    v_in_ok    integer;
BEGIN
    -- Collect the (user_id, transfer id) pairs affected by this row event.
    IF TG_TABLE_NAME = 'transfers' THEN
        IF TG_OP IN ('INSERT', 'UPDATE') THEN
            v_users := v_users || NEW.user_id;
            v_ids := v_ids || NEW.id;
        END IF;
        IF TG_OP IN ('UPDATE', 'DELETE') THEN
            v_users := v_users || OLD.user_id;
            v_ids := v_ids || OLD.id;
        END IF;
    ELSE
        IF TG_OP IN ('INSERT', 'UPDATE') AND NEW.transfer_id IS NOT NULL THEN
            v_users := v_users || NEW.user_id;
            v_ids := v_ids || NEW.transfer_id;
        END IF;
        IF TG_OP IN ('UPDATE', 'DELETE') AND OLD.transfer_id IS NOT NULL THEN
            v_users := v_users || OLD.user_id;
            v_ids := v_ids || OLD.transfer_id;
        END IF;
    END IF;

    FOR v_idx IN 1 .. COALESCE(pg_catalog.array_length(v_ids, 1), 0) LOOP
        IF v_context IS NULL OR v_context <> v_users[v_idx] THEN
            RAISE EXCEPTION USING
                ERRCODE = 'FDE02',
                MESSAGE = 'TRANSFER_INTEGRITY_VIOLATION',
                DETAIL = 'transfer integrity can only be verified in the owning user''s context';
        END IF;

        SELECT t.* INTO v_transfer
        FROM app.transfers AS t
        WHERE t.user_id = v_users[v_idx] AND t.id = v_ids[v_idx];
        IF NOT FOUND THEN
            -- The transfer itself is gone in this transaction: nothing to balance.
            CONTINUE;
        END IF;

        SELECT pg_catalog.count(*),
               pg_catalog.count(*) FILTER (
                   WHERE x.txn_type = 'TRANSFER_OUT' AND x.direction = 'DEBIT'
                     AND x.account_id = v_transfer.from_account_id),
               pg_catalog.count(*) FILTER (
                   WHERE x.txn_type = 'TRANSFER_IN' AND x.direction = 'CREDIT'
                     AND x.account_id = v_transfer.to_account_id)
          INTO v_legs, v_out_ok, v_in_ok
        FROM app.transactions AS x
        WHERE x.user_id = v_transfer.user_id
          AND x.transfer_id = v_transfer.id
          AND x.amount_inr = v_transfer.amount_inr
          AND x.txn_date = v_transfer.transfer_date
          AND x.status = v_transfer.status;

        IF v_legs <> 2 OR v_out_ok <> 1 OR v_in_ok <> 1 OR (
            SELECT pg_catalog.count(*)
            FROM app.transactions AS x
            WHERE x.user_id = v_transfer.user_id AND x.transfer_id = v_transfer.id
        ) <> 2 THEN
            RAISE EXCEPTION USING
                ERRCODE = 'FDE02',
                MESSAGE = 'TRANSFER_INTEGRITY_VIOLATION',
                DETAIL = 'a transfer needs exactly one TRANSFER_OUT and one TRANSFER_IN leg '
                         'matching its accounts, amount, date and status';
        END IF;
    END LOOP;

    RETURN NULL;
END;
$$
"""

# Fail-closed proof that the revision left no privilege behind.
VERIFY_SQL = """
DO $verify$
DECLARE
    v_owner  text;
    v_secdef boolean;
    v_config text[];
    v_oid    oid;
BEGIN
    SELECT p.oid, pg_catalog.pg_get_userbyid(p.proowner), p.prosecdef, p.proconfig
      INTO v_oid, v_owner, v_secdef, v_config
    FROM pg_catalog.pg_proc p
    JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
    WHERE n.nspname = 'app' AND p.proname = 'trg_verify_transfer_balance';

    IF v_owner IS DISTINCT FROM 'fde_integrity_validator' THEN
        RAISE EXCEPTION 'verification failed: trg_verify_transfer_balance owner is %',
            coalesce(v_owner, '<missing>');
    END IF;
    IF NOT v_secdef OR v_config IS DISTINCT FROM ARRAY['search_path=""'] THEN
        RAISE EXCEPTION
            'verification failed: validator must be SECURITY DEFINER with an empty search_path';
    END IF;
    IF EXISTS (
        SELECT 1
        FROM pg_catalog.pg_proc p, pg_catalog.aclexplode(
            coalesce(p.proacl, pg_catalog.acldefault('f', p.proowner))) a
        WHERE p.oid = v_oid AND a.grantee <> p.proowner
    ) THEN
        RAISE EXCEPTION 'verification failed: EXECUTE on the validator is granted beyond its owner';
    END IF;
    IF pg_catalog.has_schema_privilege('fde_integrity_validator', 'app', 'CREATE') THEN
        RAISE EXCEPTION 'verification failed: fde_integrity_validator still has CREATE on app';
    END IF;
END
$verify$
"""


def upgrade() -> None:
    _create_tables()

    # Phase: create the validator-owned function (v1.3.1 Section 1.2).
    op.execute(f"GRANT CREATE ON SCHEMA app TO {VALIDATOR}")
    op.execute(f"SET LOCAL ROLE {VALIDATOR}")
    op.execute(VALIDATOR_FUNCTION_SQL)
    op.execute(f"REVOKE ALL ON FUNCTION {FUNCTION} FROM PUBLIC")
    # PostgreSQL checks EXECUTE on the trigger function at CREATE TRIGGER time.
    op.execute(f"GRANT EXECUTE ON FUNCTION {FUNCTION} TO fde_migrator")
    op.execute("RESET ROLE")
    op.execute(f"REVOKE CREATE ON SCHEMA app FROM {VALIDATOR}")

    # The validator reads exactly the two tables it checks, through its own
    # fail-closed SELECT-only policies.
    for table in VALIDATED_TABLES:
        op.execute(f"GRANT SELECT ON app.{table} TO {VALIDATOR}")
        op.execute(
            f"""
            CREATE POLICY {table}_integrity_validator_read ON app.{table}
                AS PERMISSIVE
                FOR SELECT
                TO {VALIDATOR}
                USING ({POLICY_PREDICATE})
            """
        )

    for trigger, table in CONSTRAINT_TRIGGERS:
        op.execute(
            f"""
            CREATE CONSTRAINT TRIGGER {trigger}
                AFTER INSERT OR UPDATE OR DELETE ON app.{table}
                DEFERRABLE INITIALLY DEFERRED
                FOR EACH ROW
                EXECUTE FUNCTION {FUNCTION}
            """
        )

    # Withdraw the temporary EXECUTE grant (only the owner can revoke it).
    op.execute(f"SET LOCAL ROLE {VALIDATOR}")
    op.execute(f"REVOKE EXECUTE ON FUNCTION {FUNCTION} FROM fde_migrator")
    op.execute("RESET ROLE")

    for table, privileges in TABLE_GRANTS:
        _secure(table, privileges)

    op.execute(VERIFY_SQL)


def downgrade() -> None:
    for trigger, table in CONSTRAINT_TRIGGERS:
        op.execute(f"DROP TRIGGER IF EXISTS {trigger} ON app.{table}")
    for table, _ in reversed(TABLE_GRANTS):
        op.execute(f"DROP POLICY IF EXISTS {table}_owner_isolation ON app.{table}")
    for table in reversed(VALIDATED_TABLES):
        op.execute(f"DROP POLICY IF EXISTS {table}_integrity_validator_read ON app.{table}")
    # Reverse dependency order: decisions -> transactions -> transfers.
    op.execute("DROP TABLE IF EXISTS app.snapshot_transaction_decisions")
    op.execute("DROP TABLE IF EXISTS app.transactions")
    op.execute("DROP TABLE IF EXISTS app.transfers")

    # Only the owner may drop the function: switch to it (needs the temporary
    # membership that infra/postgres/run-migrations.sh provides).
    exists = (
        op.get_bind()
        .execute(
            text(
                "SELECT count(*) FROM pg_catalog.pg_proc p "
                "JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace "
                "WHERE n.nspname = 'app' AND p.proname = 'trg_verify_transfer_balance'"
            )
        )
        .scalar_one()
    )
    if exists:
        op.execute(f"SET LOCAL ROLE {VALIDATOR}")
        op.execute(f"DROP FUNCTION {FUNCTION}")
        op.execute("RESET ROLE")
