"""Alembic environment (Architecture v1.3; ``app`` schema owned by fde_migrator, ADR-0007).

* Connects only through DIRECT_DATABASE_URL, i.e. as ``fde_migrator``.
* Keeps the version table in the ``app`` schema (``app.alembic_version``).
* Refuses to run when DIRECT_DATABASE_URL is missing or not PostgreSQL.
"""

from __future__ import annotations

import os
from logging.config import fileConfig

from alembic import context
from dotenv import load_dotenv
from sqlalchemy import create_engine, pool

from app.core.config import ROOT_ENV_FILE, normalize_database_url
from app.db.base import APP_SCHEMA, Base

load_dotenv(ROOT_ENV_FILE, override=False)

config = context.config
if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name, disable_existing_loggers=False)
target_metadata = Base.metadata


def _direct_database_url() -> str:
    raw = os.environ.get("DIRECT_DATABASE_URL", "").strip()
    if not raw:
        raise RuntimeError(
            "DIRECT_DATABASE_URL is not set. Alembic runs only as fde_migrator "
            "through DIRECT_DATABASE_URL (see .env.example)."
        )
    return normalize_database_url(raw)


def _include_name(name: str | None, type_: str, parent_names: object) -> bool:
    # Autogenerate only ever looks at the application schema.
    if type_ == "schema":
        return name == APP_SCHEMA
    return True


def run_migrations_offline() -> None:
    context.configure(
        url=_direct_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        version_table_schema=APP_SCHEMA,
        include_schemas=True,
        include_name=_include_name,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(
        _direct_database_url(),
        poolclass=pool.NullPool,
        connect_args={"application_name": "fde-alembic"},
    )
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            version_table_schema=APP_SCHEMA,
            include_schemas=True,
            include_name=_include_name,
            transaction_per_migration=True,
        )
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
