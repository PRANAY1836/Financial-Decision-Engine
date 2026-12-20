"""Savings goals, planned allocations and CSV import (Milestone 6).

ADR-0006 (savings goals and EARMARK allocations), ADR-0007 (tenant isolation,
composite FKs), ADR-0009 (nothing is hard-deleted by the application).

* Every new table lives in ``app``, is owned by ``fde_migrator``, has no
  privileges for ``PUBLIC``/``anon``/``authenticated`` and has ENABLE + FORCE
  row-level security with the same fail-closed ``fde_rls_user`` policy as
  Milestones 3-5.
* ``fde_rls_user`` gets SELECT, INSERT, UPDATE on all four tables and never
  DELETE: goals are archived, allocations skipped, import batches and rows are
  kept as the audit trail of what was imported.
* Nullable composite FKs use the PostgreSQL 15+ column-list action
  ``ON DELETE SET NULL (<column>)``, so deleting the parent clears only that
  column and never the shared, NOT NULL ``user_id``.
* ``app.transactions.import_batch_id`` links an imported transaction to its
  batch (nullable; manual transactions keep NULL).
* Three CHECKs go beyond the brief's DDL (documented deviations): the batch row
  counters add up (``valid + duplicate + error = total`` and
  ``imported <= valid``); every non-ERROR row has its four parsed fields and
  every ERROR row an ``error_message``; only an IMPORTED row may point at a
  transaction.
* Constraint names stay within PostgreSQL's 63-byte identifier limit (two FK
  names abbreviate ``account`` to ``acct`` and ``transaction`` to ``txn``).

No function, trigger or role switch: like 0005, this revision needs no
temporary membership, but it still runs through
``infra/postgres/run-migrations.sh`` like every other revision.

Revision ID: 0006_savings_goals_and_csv_import
Revises: 0005_budgets_recurring_occurrences
Create Date: 2026-12-20
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0006_savings_goals_and_csv_import"
down_revision: str | None = "0005_budgets_recurring_occurrences"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

POLICY_PREDICATE = "user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid"
RLS_PRIVILEGES = "SELECT, INSERT, UPDATE"

# In creation (dependency) order; downgrade drops them in reverse.
TABLES = (
    "savings_goals",
    "planned_savings_allocations",
    "csv_import_batches",
    "csv_import_rows",
)


def _secure(table: str) -> None:
    op.execute(f"REVOKE ALL ON app.{table} FROM PUBLIC, anon, authenticated")
    op.execute(f"GRANT {RLS_PRIVILEGES} ON app.{table} TO fde_rls_user")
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


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.savings_goals (
            id                   uuid          NOT NULL DEFAULT gen_random_uuid(),
            user_id              uuid          NOT NULL,
            name                 varchar(120)  NOT NULL,
            target_amount_inr    numeric(14,2) NOT NULL,
            target_date          date,
            dedicated_account_id uuid,
            is_archived          boolean       NOT NULL DEFAULT false,
            note                 varchar(280),
            created_at           timestamptz   NOT NULL DEFAULT now(),
            updated_at           timestamptz   NOT NULL DEFAULT now(),
            CONSTRAINT pk_savings_goals PRIMARY KEY (id),
            CONSTRAINT uq_savings_goals_user_id_id UNIQUE (user_id, id),
            CONSTRAINT fk_savings_goals_user_id_user_profiles
                FOREIGN KEY (user_id) REFERENCES app.user_profiles (user_id),
            CONSTRAINT fk_savings_goals_user_id_dedicated_account_id_accounts
                FOREIGN KEY (user_id, dedicated_account_id) REFERENCES app.accounts (user_id, id)
                ON DELETE SET NULL (dedicated_account_id),
            CONSTRAINT ck_savings_goals_target_amount_inr_positive
                CHECK (target_amount_inr > 0)
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_savings_goals_user_id_active_name "
        "ON app.savings_goals (user_id, lower(name)) WHERE NOT is_archived"
    )

    op.execute(
        """
        CREATE TABLE app.planned_savings_allocations (
            id                uuid          NOT NULL DEFAULT gen_random_uuid(),
            user_id           uuid          NOT NULL,
            goal_id           uuid          NOT NULL,
            source_account_id uuid,
            allocation_mode   varchar(20)   NOT NULL DEFAULT 'EARMARK',
            allocation_date   date          NOT NULL,
            amount_inr        numeric(14,2) NOT NULL,
            status            varchar(20)   NOT NULL DEFAULT 'PLANNED',
            note              varchar(280),
            created_at        timestamptz   NOT NULL DEFAULT now(),
            updated_at        timestamptz   NOT NULL DEFAULT now(),
            CONSTRAINT pk_planned_savings_allocations PRIMARY KEY (id),
            CONSTRAINT uq_planned_savings_allocations_user_id_id UNIQUE (user_id, id),
            CONSTRAINT fk_planned_savings_allocations_user_id_user_profiles
                FOREIGN KEY (user_id) REFERENCES app.user_profiles (user_id),
            CONSTRAINT fk_planned_savings_allocations_user_id_goal_id_savings_goals
                FOREIGN KEY (user_id, goal_id) REFERENCES app.savings_goals (user_id, id),
            CONSTRAINT fk_planned_savings_allocations_user_id_source_acct_id_accounts
                FOREIGN KEY (user_id, source_account_id) REFERENCES app.accounts (user_id, id)
                ON DELETE SET NULL (source_account_id),
            CONSTRAINT ck_planned_savings_allocations_allocation_mode
                CHECK (allocation_mode = 'EARMARK'),
            CONSTRAINT ck_planned_savings_allocations_amount_inr_positive
                CHECK (amount_inr > 0),
            CONSTRAINT ck_planned_savings_allocations_status
                CHECK (status IN ('PLANNED', 'COMPLETED', 'SKIPPED'))
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_planned_savings_allocations_user_id_allocation_date "
        "ON app.planned_savings_allocations (user_id, allocation_date ASC, id ASC)"
    )

    op.execute(
        """
        CREATE TABLE app.csv_import_batches (
            id             uuid         NOT NULL DEFAULT gen_random_uuid(),
            user_id        uuid         NOT NULL,
            account_id     uuid         NOT NULL,
            filename       varchar(255) NOT NULL,
            file_sha256    char(64)     NOT NULL,
            status         varchar(20)  NOT NULL DEFAULT 'PREVIEWED',
            total_rows     integer      NOT NULL DEFAULT 0,
            valid_rows     integer      NOT NULL DEFAULT 0,
            duplicate_rows integer      NOT NULL DEFAULT 0,
            error_rows     integer      NOT NULL DEFAULT 0,
            imported_rows  integer      NOT NULL DEFAULT 0,
            committed_at   timestamptz,
            created_at     timestamptz  NOT NULL DEFAULT now(),
            updated_at     timestamptz  NOT NULL DEFAULT now(),
            CONSTRAINT pk_csv_import_batches PRIMARY KEY (id),
            CONSTRAINT uq_csv_import_batches_user_id_id UNIQUE (user_id, id),
            CONSTRAINT fk_csv_import_batches_user_id_user_profiles
                FOREIGN KEY (user_id) REFERENCES app.user_profiles (user_id),
            CONSTRAINT fk_csv_import_batches_user_id_account_id_accounts
                FOREIGN KEY (user_id, account_id) REFERENCES app.accounts (user_id, id),
            CONSTRAINT ck_csv_import_batches_status
                CHECK (status IN ('PREVIEWED', 'COMMITTED', 'FAILED')),
            CONSTRAINT ck_csv_import_batches_total_rows_non_negative CHECK (total_rows >= 0),
            CONSTRAINT ck_csv_import_batches_valid_rows_non_negative CHECK (valid_rows >= 0),
            CONSTRAINT ck_csv_import_batches_duplicate_rows_non_negative
                CHECK (duplicate_rows >= 0),
            CONSTRAINT ck_csv_import_batches_error_rows_non_negative CHECK (error_rows >= 0),
            CONSTRAINT ck_csv_import_batches_imported_rows_non_negative
                CHECK (imported_rows >= 0),
            -- Deviation (hardening): the counters always add up.
            CONSTRAINT ck_csv_import_batches_row_counts
                CHECK (
                    valid_rows + duplicate_rows + error_rows = total_rows
                    AND imported_rows <= valid_rows
                ),
            CONSTRAINT ck_csv_import_batches_committed_at
                CHECK (
                    (status = 'COMMITTED' AND committed_at IS NOT NULL)
                    OR (status <> 'COMMITTED' AND committed_at IS NULL)
                )
        )
        """
    )

    op.execute(
        """
        CREATE TABLE app.csv_import_rows (
            id                       uuid          NOT NULL DEFAULT gen_random_uuid(),
            user_id                  uuid          NOT NULL,
            batch_id                 uuid          NOT NULL,
            row_number               integer       NOT NULL,
            row_fingerprint          char(64)      NOT NULL,
            status                   varchar(20)   NOT NULL,
            parsed_txn_date          date,
            parsed_txn_type          varchar(20),
            parsed_amount_inr        numeric(14,2),
            parsed_merchant_or_title varchar(160),
            parsed_category_id       uuid,
            error_message            varchar(280),
            created_transaction_id   uuid,
            created_at               timestamptz   NOT NULL DEFAULT now(),
            CONSTRAINT pk_csv_import_rows PRIMARY KEY (id),
            CONSTRAINT uq_csv_import_rows_user_id_id UNIQUE (user_id, id),
            CONSTRAINT uq_csv_import_rows_user_id_batch_id_row_number
                UNIQUE (user_id, batch_id, row_number),
            CONSTRAINT fk_csv_import_rows_user_id_user_profiles
                FOREIGN KEY (user_id) REFERENCES app.user_profiles (user_id),
            CONSTRAINT fk_csv_import_rows_user_id_batch_id_csv_import_batches
                FOREIGN KEY (user_id, batch_id) REFERENCES app.csv_import_batches (user_id, id),
            CONSTRAINT fk_csv_import_rows_user_id_parsed_category_id_categories
                FOREIGN KEY (user_id, parsed_category_id) REFERENCES app.categories (user_id, id)
                ON DELETE SET NULL (parsed_category_id),
            CONSTRAINT fk_csv_import_rows_user_id_created_txn_id_transactions
                FOREIGN KEY (user_id, created_transaction_id)
                REFERENCES app.transactions (user_id, id)
                ON DELETE SET NULL (created_transaction_id),
            CONSTRAINT ck_csv_import_rows_row_number_positive CHECK (row_number >= 1),
            CONSTRAINT ck_csv_import_rows_status
                CHECK (status IN ('VALID', 'DUPLICATE', 'ERROR', 'IMPORTED', 'SKIPPED')),
            CONSTRAINT ck_csv_import_rows_parsed_txn_type
                CHECK (
                    parsed_txn_type IS NULL
                    OR parsed_txn_type IN ('EXPENSE', 'INCOME', 'REFUND')
                ),
            CONSTRAINT ck_csv_import_rows_parsed_amount_inr_positive
                CHECK (parsed_amount_inr IS NULL OR parsed_amount_inr > 0),
            -- Deviation (hardening): a row that parsed has all four fields;
            -- an ERROR row says why.
            CONSTRAINT ck_csv_import_rows_parsed_fields
                CHECK (
                    (status = 'ERROR' AND error_message IS NOT NULL)
                    OR (status <> 'ERROR'
                        AND parsed_txn_date IS NOT NULL
                        AND parsed_txn_type IS NOT NULL
                        AND parsed_amount_inr IS NOT NULL
                        AND parsed_merchant_or_title IS NOT NULL)
                ),
            -- Deviation (hardening): only an IMPORTED row points at a transaction.
            CONSTRAINT ck_csv_import_rows_created_transaction
                CHECK (created_transaction_id IS NULL OR status = 'IMPORTED')
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_csv_import_rows_user_id_row_fingerprint "
        "ON app.csv_import_rows (user_id, row_fingerprint)"
    )

    op.execute("ALTER TABLE app.transactions ADD COLUMN import_batch_id uuid")
    op.execute(
        """
        ALTER TABLE app.transactions
            ADD CONSTRAINT fk_transactions_user_id_import_batch_id_csv_import_batches
            FOREIGN KEY (user_id, import_batch_id)
            REFERENCES app.csv_import_batches (user_id, id)
            ON DELETE SET NULL (import_batch_id)
        """
    )

    for table in TABLES:
        _secure(table)


def downgrade() -> None:
    op.execute(
        "ALTER TABLE app.transactions DROP CONSTRAINT IF EXISTS "
        "fk_transactions_user_id_import_batch_id_csv_import_batches"
    )
    op.execute("ALTER TABLE app.transactions DROP COLUMN IF EXISTS import_batch_id")
    for table in reversed(TABLES):
        op.execute(f"DROP POLICY IF EXISTS {table}_owner_isolation ON app.{table}")
    # Reverse dependency order: rows -> batches -> allocations -> goals.
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS app.{table}")
