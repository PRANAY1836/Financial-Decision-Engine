"""Saved purchase scenarios for the Purchase Impact Simulator (Milestone 8).

ADR-0007 (tenant isolation), ADR-0009 (nothing is hard-deleted by the
application), ADR-0010 (EMI horizon separation and NO_COST_EMI).

* ``app.purchase_scenarios`` (table 15 of 18) lives in ``app``, is owned by
  ``fde_migrator``, has no privileges for ``PUBLIC``/``anon``/``authenticated``
  and has ENABLE + FORCE row-level security with the same fail-closed
  ``fde_rls_user`` policy as Milestones 3-6.
* ``fde_rls_user`` gets SELECT, INSERT, UPDATE and never DELETE: a scenario is
  archived (``is_archived = true``), never deleted.
* A scenario stores only the inputs. Every evaluation is recomputed against the
  live baseline and nothing about the result is persisted.
* The EMI terms (``emi_mode``, ``tenure_months``, ``annual_interest_rate_pct``)
  are all set or all NULL; a scenario without them is a cash purchase.
* The brief's DDL says ``REFERENCES app.user_profiles(id)``; the profile key
  column is ``user_id`` (revision 0002), so the FK references
  ``app.user_profiles (user_id)`` like every earlier table (documented
  deviation).
* One CHECK goes beyond the brief's DDL (documented deviation): a scenario
  without EMI terms keeps the EMI-only columns at their defaults (no down
  payment, no processing fee, no GST on interest).
* Constraint names stay within PostgreSQL's 63-byte identifier limit.

No function, trigger or role switch: like 0005 and 0006, this revision needs no
temporary membership, but it still runs through
``infra/postgres/run-migrations.sh`` like every other revision.

Revision ID: 0007_purchase_scenarios
Revises: 0006_savings_goals_and_csv_import
Create Date: 2026-12-20
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0007_purchase_scenarios"
down_revision: str | None = "0006_savings_goals_and_csv_import"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

POLICY_PREDICATE = "user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid"
RLS_PRIVILEGES = "SELECT, INSERT, UPDATE"

TABLES = ("purchase_scenarios",)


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
        CREATE TABLE app.purchase_scenarios (
            id                       uuid          NOT NULL DEFAULT gen_random_uuid(),
            user_id                  uuid          NOT NULL,
            title                    varchar(160)  NOT NULL,
            purchase_amount_inr      numeric(14,2) NOT NULL,
            target_date              date          NOT NULL,
            horizon_days             integer       NOT NULL DEFAULT 30,
            income_certainty         varchar(24)   NOT NULL DEFAULT 'CONFIRMED_ONLY',
            emi_mode                 varchar(24),
            down_payment_inr         numeric(14,2) NOT NULL DEFAULT 0.00,
            tenure_months            integer,
            annual_interest_rate_pct numeric(6,3),
            processing_fee_inr       numeric(14,2) NOT NULL DEFAULT 0.00,
            apply_gst_on_interest    boolean       NOT NULL DEFAULT false,
            notes                    text,
            is_archived              boolean       NOT NULL DEFAULT false,
            created_at               timestamptz   NOT NULL DEFAULT now(),
            updated_at               timestamptz   NOT NULL DEFAULT now(),
            CONSTRAINT pk_purchase_scenarios PRIMARY KEY (id),
            CONSTRAINT uq_purchase_scenarios_user_id_id UNIQUE (user_id, id),
            -- Deviation: the brief names user_profiles(id); the key column is user_id.
            CONSTRAINT fk_purchase_scenarios_user_id_user_profiles
                FOREIGN KEY (user_id) REFERENCES app.user_profiles (user_id),
            CONSTRAINT ck_purchase_scenarios_title_not_blank
                CHECK (btrim(title) <> ''),
            CONSTRAINT ck_purchase_scenarios_purchase_amount_inr_positive
                CHECK (purchase_amount_inr > 0),
            CONSTRAINT ck_purchase_scenarios_horizon_days_range
                CHECK (horizon_days BETWEEN 1 AND 365),
            CONSTRAINT ck_purchase_scenarios_income_certainty
                CHECK (income_certainty IN ('CONFIRMED_ONLY', 'INCLUDE_ESTIMATED')),
            CONSTRAINT ck_purchase_scenarios_emi_mode
                CHECK (emi_mode IN ('REDUCING_BALANCE', 'FLAT_RATE', 'NO_COST_EMI')),
            CONSTRAINT ck_purchase_scenarios_down_payment_inr_range
                CHECK (down_payment_inr >= 0 AND down_payment_inr < purchase_amount_inr),
            CONSTRAINT ck_purchase_scenarios_tenure_months_range
                CHECK (tenure_months BETWEEN 1 AND 120),
            CONSTRAINT ck_purchase_scenarios_annual_interest_rate_pct_range
                CHECK (annual_interest_rate_pct BETWEEN 0 AND 100),
            CONSTRAINT ck_purchase_scenarios_processing_fee_inr_non_negative
                CHECK (processing_fee_inr >= 0),
            CONSTRAINT ck_purchase_scenarios_emi_terms
                CHECK (
                    (emi_mode IS NULL AND tenure_months IS NULL
                        AND annual_interest_rate_pct IS NULL)
                    OR (emi_mode IS NOT NULL AND tenure_months IS NOT NULL
                        AND annual_interest_rate_pct IS NOT NULL)
                ),
            -- Deviation (hardening): without EMI terms the EMI-only columns keep defaults.
            CONSTRAINT ck_purchase_scenarios_cash_only_defaults
                CHECK (
                    emi_mode IS NOT NULL
                    OR (down_payment_inr = 0 AND processing_fee_inr = 0
                        AND NOT apply_gst_on_interest)
                )
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_purchase_scenarios_user_id_created_at "
        "ON app.purchase_scenarios (user_id, created_at DESC, id DESC)"
    )

    for table in TABLES:
        _secure(table)


def downgrade() -> None:
    for table in reversed(TABLES):
        op.execute(f"DROP POLICY IF EXISTS {table}_owner_isolation ON app.{table}")
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS app.{table}")
