"""Baseline: verify the bootstrap-owned ``app`` schema; create no tables.

The schema itself, the roles and the grants are created by
infra/postgres/init-roles.sh (ADR-0007). This revision only
establishes ``app.alembic_version`` and fails closed if migrations are not
running as ``fde_migrator`` or if ``app`` is owned by anyone else.

Revision ID: 0001_baseline_app_schema
Revises:
Create Date: 2026-12-13
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001_baseline_app_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    current_user, schema_owner = bind.execute(
        sa.text(
            "SELECT current_user::text, "
            "(SELECT pg_catalog.pg_get_userbyid(nspowner)::text "
            "   FROM pg_catalog.pg_namespace WHERE nspname = 'app')"
        )
    ).one()
    if current_user != "fde_migrator":
        raise RuntimeError(
            f"migrations must run as fde_migrator via DIRECT_DATABASE_URL, not {current_user!r}"
        )
    if schema_owner != "fde_migrator":
        raise RuntimeError(f"schema app must be owned by fde_migrator, found {schema_owner!r}")


def downgrade() -> None:
    # Nothing to undo: the schema and roles belong to the bootstrap, not to Alembic.
    pass
