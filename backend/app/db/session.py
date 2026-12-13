"""SQLAlchemy engine and session factory for the API runtime role (fde_api_role).

The runtime engine is built from DATABASE_URL only. DIRECT_DATABASE_URL
(fde_migrator) is used exclusively by Alembic and never here
(Architecture v1.3; roles per ADR-0007).
"""

from __future__ import annotations

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings


def create_db_engine(settings: Settings) -> Engine:
    return create_engine(
        settings.sqlalchemy_url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
        pool_timeout=settings.db_connect_timeout_seconds,
        connect_args={
            "connect_timeout": settings.db_connect_timeout_seconds,
            "application_name": "fde-api",
        },
    )


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def check_database(engine: Engine) -> None:
    """Run a trivial round trip; raises a SQLAlchemy error if the DB is unreachable."""
    with engine.connect() as conn:
        conn.execute(text("SELECT 1")).scalar_one()
