"""Accounts, categories and append-only balance snapshots (Milestone 3).

ADR-0001 (snapshot boundaries), ADR-0005 (freshness), ADR-0007 (tenant isolation).

* Every table lives in ``app``, is owned by ``fde_migrator``, has no privileges
  for ``PUBLIC``/``anon``/``authenticated`` and has ENABLE + FORCE row-level
  security with the same fail-closed policy as ``app.user_profiles``.
* ``UNIQUE (user_id, id)`` on every table is the target of tenant-safe
  composite foreign keys: a snapshot can only point at an account with the
  *same* ``user_id``. ``UNIQUE (user_id, account_id, id)`` on snapshots is the
  target for account-aware foreign keys added in Milestone 4.
* ``fde_rls_user`` gets SELECT, INSERT, UPDATE on accounts/categories (they are
  archived, never deleted) and only SELECT, INSERT on snapshots (immutable,
  append-only history). No DELETE anywhere.
* A BEFORE INSERT OR UPDATE trigger rejects any snapshot boundary more than
  5 seconds in the future with SQLSTATE ``FDE01`` (SNAPSHOT_BOUNDARY_IN_FUTURE),
  so the rule holds even for writes that bypass the API.

Revision ID: 0003_accounts_categories_snapshots
Revises: 0002_user_profiles_and_rls
Create Date: 2026-12-14
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003_accounts_categories_snapshots"
down_revision: str | None = "0002_user_profiles_and_rls"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

POLICY_PREDICATE = "user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid"

# (table, privileges granted to fde_rls_user)
TABLE_GRANTS = (
    ("accounts", "SELECT, INSERT, UPDATE"),
    ("categories", "SELECT, INSERT, UPDATE"),
    ("balance_snapshots", "SELECT, INSERT"),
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
    # This revision id is 34 characters; Alembic creates version_num as
    # varchar(32). Widening it here is the documented Alembic remedy, and it
    # happens before Alembic stamps the new id in the same transaction. The
    # wider column is kept on downgrade (the row still holds this id while the
    # downgrade runs, and a wider column is harmless for shorter ids).
    # Conditional, so a re-upgrade never needs an exclusive lock on the version table.
    op.execute(
        """
        DO $$
        BEGIN
            IF (SELECT character_maximum_length FROM information_schema.columns
                 WHERE table_schema = 'app' AND table_name = 'alembic_version'
                   AND column_name = 'version_num') < 64 THEN
                ALTER TABLE app.alembic_version ALTER COLUMN version_num TYPE varchar(64);
            END IF;
        END
        $$
        """
    )

    op.execute(
        """
        CREATE TABLE app.accounts (
            id            uuid         NOT NULL DEFAULT gen_random_uuid(),
            user_id       uuid         NOT NULL,
            name          varchar(100) NOT NULL,
            account_type  varchar(20)  NOT NULL,
            currency_code char(3)      NOT NULL DEFAULT 'INR',
            is_archived   boolean      NOT NULL DEFAULT false,
            created_at    timestamptz  NOT NULL DEFAULT now(),
            updated_at    timestamptz  NOT NULL DEFAULT now(),
            CONSTRAINT pk_accounts PRIMARY KEY (id),
            CONSTRAINT uq_accounts_user_id_id UNIQUE (user_id, id),
            CONSTRAINT fk_accounts_user_id_user_profiles
                FOREIGN KEY (user_id) REFERENCES app.user_profiles (user_id),
            CONSTRAINT ck_accounts_account_type
                CHECK (account_type IN ('BANK_SAVINGS', 'BANK_CURRENT', 'CASH', 'WALLET')),
            CONSTRAINT ck_accounts_currency_code_inr
                CHECK (currency_code = 'INR')
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_accounts_user_id_active_name "
        "ON app.accounts (user_id, lower(name)) WHERE NOT is_archived"
    )

    op.execute(
        """
        CREATE TABLE app.categories (
            id          uuid        NOT NULL DEFAULT gen_random_uuid(),
            user_id     uuid        NOT NULL,
            name        varchar(80) NOT NULL,
            kind        varchar(20) NOT NULL,
            is_system   boolean     NOT NULL DEFAULT false,
            is_archived boolean     NOT NULL DEFAULT false,
            created_at  timestamptz NOT NULL DEFAULT now(),
            updated_at  timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT pk_categories PRIMARY KEY (id),
            CONSTRAINT uq_categories_user_id_id UNIQUE (user_id, id),
            CONSTRAINT fk_categories_user_id_user_profiles
                FOREIGN KEY (user_id) REFERENCES app.user_profiles (user_id),
            CONSTRAINT ck_categories_kind CHECK (kind IN ('EXPENSE', 'INCOME'))
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_categories_user_id_kind_active_name "
        "ON app.categories (user_id, kind, lower(name)) WHERE NOT is_archived"
    )

    op.execute(
        """
        CREATE TABLE app.balance_snapshots (
            id                      uuid          NOT NULL DEFAULT gen_random_uuid(),
            user_id                 uuid          NOT NULL,
            account_id              uuid          NOT NULL,
            balance_inr             numeric(14,2) NOT NULL,
            balance_basis           varchar(20)   NOT NULL DEFAULT 'AVAILABLE',
            boundary_mode           varchar(20)   NOT NULL,
            cutoff_rank             smallint      NOT NULL,
            snapshot_date           date          NOT NULL,
            snapshot_time_at        timestamptz,
            snapshot_timezone       varchar(64)   NOT NULL,
            normalized_effective_at timestamptz   NOT NULL,
            note                    varchar(280),
            created_at              timestamptz   NOT NULL DEFAULT now(),
            CONSTRAINT pk_balance_snapshots PRIMARY KEY (id),
            CONSTRAINT uq_balance_snapshots_user_id_id UNIQUE (user_id, id),
            CONSTRAINT uq_balance_snapshots_user_id_account_id_id
                UNIQUE (user_id, account_id, id),
            CONSTRAINT fk_balance_snapshots_user_id_account_id_accounts
                FOREIGN KEY (user_id, account_id) REFERENCES app.accounts (user_id, id),
            CONSTRAINT ck_balance_snapshots_balance_basis
                CHECK (balance_basis IN ('AVAILABLE', 'LEDGER')),
            CONSTRAINT ck_balance_snapshots_boundary_mode
                CHECK (boundary_mode IN ('START_OF_DAY', 'AS_OF_TIMESTAMP', 'END_OF_DAY')),
            CONSTRAINT ck_balance_snapshots_cutoff_rank
                CHECK (cutoff_rank IN (1, 2, 3)),
            CONSTRAINT ck_balance_snapshots_boundary_mode_cutoff_rank
                CHECK (
                    (boundary_mode = 'START_OF_DAY' AND cutoff_rank = 1)
                    OR (boundary_mode = 'AS_OF_TIMESTAMP' AND cutoff_rank = 2)
                    OR (boundary_mode = 'END_OF_DAY' AND cutoff_rank = 3)
                ),
            CONSTRAINT ck_balance_snapshots_snapshot_time_at_presence
                CHECK (
                    (boundary_mode = 'AS_OF_TIMESTAMP' AND snapshot_time_at IS NOT NULL)
                    OR (boundary_mode <> 'AS_OF_TIMESTAMP' AND snapshot_time_at IS NULL)
                ),
            CONSTRAINT ck_balance_snapshots_as_of_effective_at
                CHECK (
                    boundary_mode <> 'AS_OF_TIMESTAMP'
                    OR normalized_effective_at = snapshot_time_at
                )
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_balance_snapshots_anchor ON app.balance_snapshots "
        "(user_id, account_id, normalized_effective_at DESC, cutoff_rank DESC, "
        "created_at DESC, id DESC)"
    )

    op.execute(
        """
        CREATE FUNCTION app.trg_reject_future_snapshot_boundary()
            RETURNS trigger
            LANGUAGE plpgsql
            SET search_path = ''
        AS $$
        BEGIN
            IF NEW.normalized_effective_at
                    > pg_catalog.clock_timestamp() + interval '5 seconds' THEN
                RAISE EXCEPTION USING
                    ERRCODE = 'FDE01',
                    MESSAGE = 'SNAPSHOT_BOUNDARY_IN_FUTURE',
                    DETAIL = 'normalized_effective_at is more than 5 seconds in the future';
            END IF;
            RETURN NEW;
        END;
        $$
        """
    )
    # Trigger functions cannot be called directly; nobody needs EXECUTE on it.
    op.execute("REVOKE ALL ON FUNCTION app.trg_reject_future_snapshot_boundary() FROM PUBLIC")
    op.execute(
        """
        CREATE TRIGGER balance_snapshots_reject_future_boundary
            BEFORE INSERT OR UPDATE ON app.balance_snapshots
            FOR EACH ROW
            EXECUTE FUNCTION app.trg_reject_future_snapshot_boundary()
        """
    )

    for table, privileges in TABLE_GRANTS:
        _secure(table, privileges)


def downgrade() -> None:
    op.execute(
        "DROP TRIGGER IF EXISTS balance_snapshots_reject_future_boundary ON app.balance_snapshots"
    )
    op.execute("DROP FUNCTION IF EXISTS app.trg_reject_future_snapshot_boundary()")
    for table, _ in reversed(TABLE_GRANTS):
        op.execute(f"DROP POLICY IF EXISTS {table}_owner_isolation ON app.{table}")
    op.execute("DROP TABLE IF EXISTS app.balance_snapshots")
    op.execute("DROP TABLE IF EXISTS app.categories")
    op.execute("DROP TABLE IF EXISTS app.accounts")
