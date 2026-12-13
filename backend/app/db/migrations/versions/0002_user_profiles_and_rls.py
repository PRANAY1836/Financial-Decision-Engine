"""app.user_profiles with fail-closed row-level security (Milestone 2, ADR-0007).

* ``user_id`` is the Supabase Auth subject. There is intentionally NO foreign
  key to ``auth.users`` (ADR-0007): the ``app`` schema never depends on the
  Supabase-managed ``auth`` schema.
* Only ``fde_rls_user`` gets table privileges (SELECT, INSERT, UPDATE; no
  DELETE). The runtime login role reaches them solely through
  ``SET LOCAL ROLE fde_rls_user`` inside a transaction.
* RLS is ENABLED and FORCED (the owner ``fde_migrator`` is subject to it too).
  The single policy binds every row to ``app.current_user_id``. An unset or
  empty setting yields NULL, so nothing matches: reads return zero rows and
  writes are rejected.

Revision ID: 0002_user_profiles_and_rls
Revises: 0001_baseline_app_schema
Create Date: 2026-12-13
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002_user_profiles_and_rls"
down_revision: str | None = "0001_baseline_app_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

POLICY_PREDICATE = "user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.user_profiles (
            user_id                  uuid          NOT NULL,
            display_name             varchar(120),
            timezone                 varchar(64)   NOT NULL DEFAULT 'Asia/Kolkata',
            currency_code            char(3)       NOT NULL DEFAULT 'INR',
            safety_buffer_inr        numeric(14,2) NOT NULL DEFAULT 0.00,
            default_horizon_days     integer       NOT NULL DEFAULT 30,
            default_income_certainty varchar(20)   NOT NULL DEFAULT 'CONFIRMED_ONLY',
            deletion_requested_at    timestamptz,
            created_at               timestamptz   NOT NULL DEFAULT now(),
            updated_at               timestamptz   NOT NULL DEFAULT now(),
            CONSTRAINT pk_user_profiles PRIMARY KEY (user_id),
            CONSTRAINT ck_user_profiles_currency_code_inr
                CHECK (currency_code = 'INR'),
            CONSTRAINT ck_user_profiles_safety_buffer_inr_non_negative
                CHECK (safety_buffer_inr >= 0),
            CONSTRAINT ck_user_profiles_default_horizon_days_range
                CHECK (default_horizon_days BETWEEN 1 AND 365),
            CONSTRAINT ck_user_profiles_default_income_certainty
                CHECK (default_income_certainty IN ('CONFIRMED_ONLY', 'INCLUDE_ESTIMATED'))
        )
        """
    )
    op.execute("REVOKE ALL ON app.user_profiles FROM PUBLIC, anon, authenticated")
    op.execute("GRANT SELECT, INSERT, UPDATE ON app.user_profiles TO fde_rls_user")
    op.execute("ALTER TABLE app.user_profiles ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.user_profiles FORCE ROW LEVEL SECURITY")
    op.execute(
        f"""
        CREATE POLICY user_profiles_owner_isolation ON app.user_profiles
            AS PERMISSIVE
            FOR ALL
            TO fde_rls_user
            USING ({POLICY_PREDICATE})
            WITH CHECK ({POLICY_PREDICATE})
        """
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS user_profiles_owner_isolation ON app.user_profiles")
    op.execute("DROP TABLE IF EXISTS app.user_profiles")
