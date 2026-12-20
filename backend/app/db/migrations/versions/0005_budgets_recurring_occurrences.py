"""Budgets, recurring rules and scheduled occurrences (Milestone 5).

ADR-0004 (recurring rules and occurrences), ADR-0005 (deterministic recurrence
with month-end clamping), ADR-0007 (tenant isolation, composite FKs),
ADR-0009 (status-coupled settlement, never hard-deleted).

* Every table lives in ``app``, is owned by ``fde_migrator``, has no privileges
  for ``PUBLIC``/``anon``/``authenticated`` and has ENABLE + FORCE row-level
  security with the same fail-closed ``fde_rls_user`` policy as Milestones 3-4.
* ``fde_rls_user`` privileges:
  - ``app.budgets``: SELECT, INSERT, UPDATE, DELETE (a monthly limit is a
    setting that can be removed);
  - ``app.recurring_rules``: SELECT, INSERT, UPDATE (deactivated with
    ``is_active = false``, never deleted);
  - ``app.scheduled_occurrences``: SELECT, INSERT, UPDATE (skipped or settled,
    never deleted).
* Nullable composite FKs use the PostgreSQL 15+ column-list action
  ``ON DELETE SET NULL (<column>)``, so deleting the parent clears only that
  column and never the shared, NOT NULL ``user_id``.
* ``ck_scheduled_occurrences_status_fields`` couples every settlement column to
  ``status`` (ADR-0009).
* The certainty CHECKs say ``certainty IS NOT NULL AND certainty IN (...)``:
  a CHECK passes when it evaluates to NULL, and ``NULL IN (...)`` is NULL, so
  without the explicit test an INCOME row with no certainty would be accepted.
* Constraint names stay within PostgreSQL's 63-byte identifier limit (the
  matched-transaction FK abbreviates ``transaction`` to ``txn``).

No function, trigger or role switch: unlike 0004 this revision needs no
temporary membership, but it still runs through
``infra/postgres/run-migrations.sh`` like every other revision.

Revision ID: 0005_budgets_recurring_occurrences
Revises: 0004_transactions_transfers_decisions
Create Date: 2026-12-20
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005_budgets_recurring_occurrences"
down_revision: str | None = "0004_transactions_transfers_decisions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

POLICY_PREDICATE = "user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid"

# (table, privileges granted to fde_rls_user), in creation order.
TABLE_GRANTS = (
    ("budgets", "SELECT, INSERT, UPDATE, DELETE"),
    ("recurring_rules", "SELECT, INSERT, UPDATE"),
    ("scheduled_occurrences", "SELECT, INSERT, UPDATE"),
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


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.budgets (
            id          uuid          NOT NULL DEFAULT gen_random_uuid(),
            user_id     uuid          NOT NULL,
            category_id uuid          NOT NULL,
            month_start date          NOT NULL,
            limit_inr   numeric(14,2) NOT NULL,
            created_at  timestamptz   NOT NULL DEFAULT now(),
            updated_at  timestamptz   NOT NULL DEFAULT now(),
            CONSTRAINT pk_budgets PRIMARY KEY (id),
            CONSTRAINT uq_budgets_user_id_id UNIQUE (user_id, id),
            CONSTRAINT uq_budgets_user_id_category_id_month_start
                UNIQUE (user_id, category_id, month_start),
            CONSTRAINT fk_budgets_user_id_user_profiles
                FOREIGN KEY (user_id) REFERENCES app.user_profiles (user_id),
            CONSTRAINT fk_budgets_user_id_category_id_categories
                FOREIGN KEY (user_id, category_id) REFERENCES app.categories (user_id, id),
            CONSTRAINT ck_budgets_month_start_first_day
                CHECK (EXTRACT(DAY FROM month_start) = 1),
            CONSTRAINT ck_budgets_limit_inr_positive CHECK (limit_inr > 0)
        )
        """
    )

    op.execute(
        """
        CREATE TABLE app.recurring_rules (
            id          uuid          NOT NULL DEFAULT gen_random_uuid(),
            user_id     uuid          NOT NULL,
            account_id  uuid          NOT NULL,
            category_id uuid,
            title       varchar(160)  NOT NULL,
            rule_type   varchar(20)   NOT NULL,
            amount_inr  numeric(14,2) NOT NULL,
            certainty   varchar(20),
            cadence     varchar(20)   NOT NULL,
            anchor_date date          NOT NULL,
            end_date    date,
            is_active   boolean       NOT NULL DEFAULT true,
            note        varchar(280),
            created_at  timestamptz   NOT NULL DEFAULT now(),
            updated_at  timestamptz   NOT NULL DEFAULT now(),
            CONSTRAINT pk_recurring_rules PRIMARY KEY (id),
            CONSTRAINT uq_recurring_rules_user_id_id UNIQUE (user_id, id),
            CONSTRAINT fk_recurring_rules_user_id_user_profiles
                FOREIGN KEY (user_id) REFERENCES app.user_profiles (user_id),
            CONSTRAINT fk_recurring_rules_user_id_account_id_accounts
                FOREIGN KEY (user_id, account_id) REFERENCES app.accounts (user_id, id),
            CONSTRAINT fk_recurring_rules_user_id_category_id_categories
                FOREIGN KEY (user_id, category_id) REFERENCES app.categories (user_id, id)
                ON DELETE SET NULL (category_id),
            CONSTRAINT ck_recurring_rules_rule_type CHECK (rule_type IN ('EXPENSE', 'INCOME')),
            CONSTRAINT ck_recurring_rules_amount_inr_positive CHECK (amount_inr > 0),
            CONSTRAINT ck_recurring_rules_certainty
                CHECK (
                    (rule_type = 'INCOME' AND certainty IS NOT NULL
                        AND certainty IN ('CONFIRMED', 'ESTIMATED'))
                    OR (rule_type = 'EXPENSE' AND certainty IS NULL)
                ),
            CONSTRAINT ck_recurring_rules_cadence
                CHECK (cadence IN ('WEEKLY', 'BIWEEKLY', 'MONTHLY', 'QUARTERLY', 'YEARLY')),
            CONSTRAINT ck_recurring_rules_end_date
                CHECK (end_date IS NULL OR end_date >= anchor_date)
        )
        """
    )

    op.execute(
        """
        CREATE TABLE app.scheduled_occurrences (
            id                     uuid          NOT NULL DEFAULT gen_random_uuid(),
            user_id                uuid          NOT NULL,
            rule_id                uuid,
            account_id             uuid          NOT NULL,
            category_id            uuid,
            title                  varchar(160)  NOT NULL,
            occurrence_type        varchar(20)   NOT NULL,
            expected_date          date          NOT NULL,
            expected_amount_inr    numeric(14,2) NOT NULL,
            certainty              varchar(20),
            status                 varchar(30)   NOT NULL DEFAULT 'PENDING',
            matched_transaction_id uuid,
            settled_date           date,
            settled_amount_inr     numeric(14,2),
            settlement_timezone    varchar(64),
            settled_at             timestamptz,
            settlement_note        varchar(280),
            created_at             timestamptz   NOT NULL DEFAULT now(),
            updated_at             timestamptz   NOT NULL DEFAULT now(),
            CONSTRAINT pk_scheduled_occurrences PRIMARY KEY (id),
            CONSTRAINT uq_scheduled_occurrences_user_id_id UNIQUE (user_id, id),
            CONSTRAINT fk_scheduled_occurrences_user_id_user_profiles
                FOREIGN KEY (user_id) REFERENCES app.user_profiles (user_id),
            CONSTRAINT fk_scheduled_occurrences_user_id_account_id_accounts
                FOREIGN KEY (user_id, account_id) REFERENCES app.accounts (user_id, id),
            CONSTRAINT fk_scheduled_occurrences_user_id_rule_id_recurring_rules
                FOREIGN KEY (user_id, rule_id) REFERENCES app.recurring_rules (user_id, id)
                ON DELETE SET NULL (rule_id),
            CONSTRAINT fk_scheduled_occurrences_user_id_category_id_categories
                FOREIGN KEY (user_id, category_id) REFERENCES app.categories (user_id, id)
                ON DELETE SET NULL (category_id),
            CONSTRAINT fk_scheduled_occurrences_user_id_matched_txn_id_transactions
                FOREIGN KEY (user_id, matched_transaction_id)
                REFERENCES app.transactions (user_id, id)
                ON DELETE SET NULL (matched_transaction_id),
            CONSTRAINT ck_scheduled_occurrences_occurrence_type
                CHECK (occurrence_type IN ('EXPENSE', 'INCOME')),
            CONSTRAINT ck_scheduled_occurrences_expected_amount_inr_positive
                CHECK (expected_amount_inr > 0),
            CONSTRAINT ck_scheduled_occurrences_certainty
                CHECK (
                    (occurrence_type = 'INCOME' AND certainty IS NOT NULL
                        AND certainty IN ('CONFIRMED', 'ESTIMATED'))
                    OR (occurrence_type = 'EXPENSE' AND certainty IS NULL)
                ),
            CONSTRAINT ck_scheduled_occurrences_status
                CHECK (
                    status IN ('PENDING', 'SKIPPED', 'SETTLED_WITH_TXN', 'SETTLED_MANUAL_NO_TXN')
                ),
            -- ADR-0009: settlement columns are set exactly for the settled states.
            CONSTRAINT ck_scheduled_occurrences_status_fields
                CHECK (
                    (status IN ('PENDING', 'SKIPPED')
                        AND matched_transaction_id IS NULL
                        AND settled_date IS NULL
                        AND settled_amount_inr IS NULL
                        AND settlement_timezone IS NULL
                        AND settled_at IS NULL)
                    OR (status = 'SETTLED_WITH_TXN'
                        AND matched_transaction_id IS NOT NULL
                        AND settled_date IS NOT NULL
                        AND settled_amount_inr IS NOT NULL
                        AND settled_amount_inr > 0
                        AND settled_at IS NOT NULL)
                    OR (status = 'SETTLED_MANUAL_NO_TXN'
                        AND matched_transaction_id IS NULL
                        AND settled_date IS NOT NULL
                        AND settled_amount_inr IS NOT NULL
                        AND settled_amount_inr > 0
                        AND settlement_timezone IS NOT NULL
                        AND settled_at IS NOT NULL)
                )
        )
        """
    )
    # One materialized occurrence per rule and date: re-materializing is idempotent.
    op.execute(
        "CREATE UNIQUE INDEX ux_scheduled_occurrences_user_id_rule_id_expected_date "
        "ON app.scheduled_occurrences (user_id, rule_id, expected_date) "
        "WHERE rule_id IS NOT NULL"
    )
    # A transaction settles at most one occurrence.
    op.execute(
        "CREATE UNIQUE INDEX ux_scheduled_occurrences_user_id_matched_transaction_id "
        "ON app.scheduled_occurrences (user_id, matched_transaction_id) "
        "WHERE matched_transaction_id IS NOT NULL"
    )
    op.execute(
        "CREATE INDEX ix_scheduled_occurrences_user_id_expected_date "
        "ON app.scheduled_occurrences (user_id, expected_date ASC, id ASC)"
    )

    for table, privileges in TABLE_GRANTS:
        _secure(table, privileges)


def downgrade() -> None:
    for table, _ in reversed(TABLE_GRANTS):
        op.execute(f"DROP POLICY IF EXISTS {table}_owner_isolation ON app.{table}")
    # Reverse dependency order: occurrences -> rules -> budgets.
    op.execute("DROP TABLE IF EXISTS app.scheduled_occurrences")
    op.execute("DROP TABLE IF EXISTS app.recurring_rules")
    op.execute("DROP TABLE IF EXISTS app.budgets")
