"""Account deletion worker (Milestone 11; ADR-0009 three-step deletion and purge).

Runs as its own process, never inside the API:

    uv run python -m app.workers.account_deletion [--once]

It connects with ``WORKER_DATABASE_URL`` (``fde_deletion_worker``), a role
with no table privileges at all: it can only call the three
``fde_deletion_executor``-owned routines granted to it. The Supabase service
role key (``SUPABASE_SERVICE_ROLE_KEY``) is read here only; the API settings
never load it and nothing here is reachable from an API route.

One job, in its own short transactions:

1. Step 1, claim: ``app.claim_deletion_job(lease)`` leases one due
   ``PENDING_AUTH_DELETION`` or ``AUTH_DELETED`` request (``FOR UPDATE SKIP
   LOCKED``) and commits, so the lease is visible to other workers.
2. Step 2, Auth delete (``PENDING_AUTH_DELETION`` only): the Supabase Auth admin
   ``DELETE`` runs outside any transaction, then
   ``app.record_auth_deletion_result`` stores the outcome: HTTP 200, 204 or
   404 move the request to ``AUTH_DELETED`` (due again at once), anything else
   (including a transport error) to ``FAILED``, which only an operator can
   requeue (``app.requeue_failed_deletion``, ``OPERATOR_DATABASE_URL``).
3. Step 3, purge (``AUTH_DELETED``): ``app.execute_user_purge`` deletes every
   row of the user in all 17 user-owned tables and marks the request
   ``COMPLETED`` atomically. If the purge fails, the routine rolls the purge
   back, keeps the request ``AUTH_DELETED`` (never ``FAILED``) and schedules a
   direct Step 3 retry with exponential backoff (``next_attempt_at``).

Nothing logged here contains a token, a key or a database URL.
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import DBAPIError

from app.core.config import ROOT_ENV_FILE, _validate_service_url, normalize_database_url
from app.core.logging import configure_logging
from app.db.errors import sqlstate

logger = logging.getLogger("fde.workers.account_deletion")

AUTH_DELETE_TIMEOUT_SECONDS = 10
AUTH_RESPONSE_MAX_BYTES = 4096
ERROR_SUMMARY_MAX_CHARS = 200
_SAFE_CODE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_NON_PRINTABLE = re.compile(r"[^\x20-\x7e]+")


def clean_summary(summary: str | None) -> str | None:
    """Printable ASCII on one line, bounded: PostgreSQL text cannot even carry NUL.

    The database routine redacts token-like content again (defence in depth).
    """
    if summary is None:
        return None
    cleaned = _NON_PRINTABLE.sub(" ", summary).strip()[:ERROR_SUMMARY_MAX_CHARS]
    return cleaned or None


JobStatus = Literal["PENDING_AUTH_DELETION", "AUTH_DELETED"]
JobOutcome = Literal["AUTH_DELETED", "FAILED", "COMPLETED", "PURGE_RETRY_SCHEDULED", "ERROR"]


class WorkerSettings(BaseSettings):
    """Settings for the deletion worker process only (never loaded by the API)."""

    model_config = SettingsConfigDict(
        env_file=ROOT_ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
        frozen=True,
        hide_input_in_errors=True,
    )

    worker_database_url: SecretStr = Field(validation_alias="WORKER_DATABASE_URL")
    supabase_url: str = Field(validation_alias="SUPABASE_URL")
    supabase_service_role_key: SecretStr = Field(validation_alias="SUPABASE_SERVICE_ROLE_KEY")
    lease_seconds: int = Field(
        default=60, ge=10, le=3600, validation_alias="DELETION_WORKER_LEASE_SECONDS"
    )
    poll_seconds: int = Field(
        default=10, ge=1, le=3600, validation_alias="DELETION_WORKER_POLL_SECONDS"
    )
    log_level: str = Field(default="INFO", validation_alias="LOG_LEVEL")

    @field_validator("worker_database_url", mode="before")
    @classmethod
    def _validate_database_url(cls, value: object) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("WORKER_DATABASE_URL is required")
        return normalize_database_url(value)

    @field_validator("supabase_url", mode="before")
    @classmethod
    def _validate_supabase_url(cls, value: object) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("SUPABASE_URL is required")
        return _validate_service_url(value, "SUPABASE_URL")

    @field_validator("supabase_service_role_key", mode="before")
    @classmethod
    def _validate_key(cls, value: object) -> object:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("SUPABASE_SERVICE_ROLE_KEY is required")
        return value.strip()


@dataclass(frozen=True)
class AuthDeleteResult:
    """Outcome of one Auth admin delete: the HTTP status (``None``: no response)."""

    http_status: int | None
    error_summary: str | None = None


class AuthAdminClient(Protocol):
    def delete_user(self, user_id: UUID) -> AuthDeleteResult: ...


def _error_code(body: bytes) -> str | None:
    """A short machine code from a Supabase error body; never the raw body."""
    try:
        data = json.loads(body)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    for key in ("error_code", "code", "error"):
        value = data.get(key)
        if isinstance(value, str) and _SAFE_CODE.match(value):
            return value
    return None


class SupabaseAuthAdminClient:
    """``DELETE {SUPABASE_URL}/auth/v1/admin/users/{id}`` with the service role key."""

    def __init__(
        self,
        supabase_url: str,
        service_role_key: SecretStr,
        *,
        timeout_seconds: float = AUTH_DELETE_TIMEOUT_SECONDS,
    ) -> None:
        self._base_url = supabase_url.rstrip("/")
        self._key = service_role_key
        self._timeout = timeout_seconds

    def delete_user(self, user_id: UUID) -> AuthDeleteResult:
        key = self._key.get_secret_value()
        request = urllib.request.Request(  # noqa: S310  # scheme validated in WorkerSettings
            f"{self._base_url}/auth/v1/admin/users/{user_id}",
            method="DELETE",
            headers={
                "apikey": key,
                "Authorization": f"Bearer {key}",
                "Accept": "application/json",
                "User-Agent": "fde-deletion-worker",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self._timeout) as response:  # noqa: S310
                return AuthDeleteResult(http_status=int(response.status))
        except urllib.error.HTTPError as exc:
            code = _error_code(exc.read(AUTH_RESPONSE_MAX_BYTES))
            return AuthDeleteResult(http_status=exc.code, error_summary=code)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            return AuthDeleteResult(
                http_status=None, error_summary=f"transport error ({type(exc).__name__})"
            )


@dataclass(frozen=True)
class DeletionJob:
    request_id: UUID
    user_id: UUID
    status: JobStatus
    lease_token: UUID
    lease_expires_at: datetime
    attempt_count: int


@dataclass(frozen=True)
class JobResult:
    request_id: UUID
    step: Literal["AUTH_DELETE", "DB_PURGE"]
    outcome: JobOutcome


def create_worker_engine(settings: WorkerSettings) -> Engine:
    return create_engine(
        settings.worker_database_url.get_secret_value(),
        pool_pre_ping=True,
        pool_size=1,
        max_overflow=1,
        connect_args={"connect_timeout": 5, "application_name": "fde-deletion-worker"},
    )


class AccountDeletionWorker:
    def __init__(
        self, engine: Engine, auth_client: AuthAdminClient, *, lease_seconds: int = 60
    ) -> None:
        self._engine = engine
        self._auth = auth_client
        self._lease_seconds = lease_seconds

    def claim(self) -> DeletionJob | None:
        """Step 1: lease one due job (committed before any external call)."""
        with self._engine.begin() as conn:
            row = conn.execute(
                text("SELECT * FROM app.claim_deletion_job(:lease)"),
                {"lease": self._lease_seconds},
            ).one_or_none()
        if row is None:
            return None
        status = str(row.job_status)
        if status not in ("PENDING_AUTH_DELETION", "AUTH_DELETED"):  # fail closed
            raise RuntimeError(f"claimed a job in unexpected status {status}")
        return DeletionJob(
            request_id=row.job_id,
            user_id=row.job_user_id,
            status="AUTH_DELETED" if status == "AUTH_DELETED" else "PENDING_AUTH_DELETION",
            lease_token=row.job_lease_token,
            lease_expires_at=row.job_lease_expires_at,
            attempt_count=row.job_attempt_count,
        )

    def process_one(self) -> JobResult | None:
        """Claim and run one job; ``None`` when nothing is due."""
        job = self.claim()
        if job is None:
            return None
        if job.status == "PENDING_AUTH_DELETION":
            return self._delete_auth_user(job)
        return self._purge(job)

    def run_until_idle(self, max_jobs: int = 100) -> list[JobResult]:
        """Process due jobs until none is left (or ``max_jobs`` were handled)."""
        results: list[JobResult] = []
        while len(results) < max_jobs:
            result = self.process_one()
            if result is None:
                break
            results.append(result)
        return results

    def _delete_auth_user(self, job: DeletionJob) -> JobResult:
        """Step 2: Supabase Auth admin delete, then record the outcome."""
        try:
            outcome = self._auth.delete_user(job.user_id)
        except Exception as exc:  # any client failure is a FAILED step
            outcome = AuthDeleteResult(
                http_status=None, error_summary=f"auth client error ({type(exc).__name__})"
            )
        try:
            with self._engine.begin() as conn:
                status = conn.execute(
                    text(
                        "SELECT app.record_auth_deletion_result("
                        ":request_id, :lease_token, :http_status, :error_summary)"
                    ),
                    {
                        "request_id": job.request_id,
                        "lease_token": job.lease_token,
                        "http_status": outcome.http_status,
                        "error_summary": clean_summary(outcome.error_summary),
                    },
                ).scalar_one()
        except DBAPIError as exc:
            # Typically a lost lease: the job becomes claimable again when it expires.
            logger.warning(
                "recording the auth deletion result failed",
                extra={"request_id": str(job.request_id), "sqlstate": sqlstate(exc)},
            )
            return JobResult(job.request_id, "AUTH_DELETE", "ERROR")
        logger.info(
            "auth deletion step recorded",
            extra={
                "request_id": str(job.request_id),
                "http_status": outcome.http_status,
                "status": status,
            },
        )
        return JobResult(
            job.request_id, "AUTH_DELETE", "AUTH_DELETED" if status == "AUTH_DELETED" else "FAILED"
        )

    def _purge(self, job: DeletionJob) -> JobResult:
        """Step 3: atomic purge + COMPLETED, or AUTH_DELETED with a retry backoff."""
        try:
            with self._engine.begin() as conn:
                completed = conn.execute(
                    text("SELECT app.execute_user_purge(:request_id, :lease_token)"),
                    {"request_id": job.request_id, "lease_token": job.lease_token},
                ).scalar_one()
        except DBAPIError as exc:
            # Nothing was purged (the transaction rolled back); the request stays
            # AUTH_DELETED and is claimable again once the lease expires.
            logger.warning(
                "database purge call failed",
                extra={"request_id": str(job.request_id), "sqlstate": sqlstate(exc)},
            )
            return JobResult(job.request_id, "DB_PURGE", "ERROR")
        if completed:
            logger.info("account purged", extra={"request_id": str(job.request_id)})
            return JobResult(job.request_id, "DB_PURGE", "COMPLETED")
        logger.warning(
            "database purge failed; retry scheduled", extra={"request_id": str(job.request_id)}
        )
        return JobResult(job.request_id, "DB_PURGE", "PURGE_RETRY_SCHEDULED")


def run_forever(
    worker: AccountDeletionWorker,
    poll_seconds: float,
    *,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    while True:
        try:
            worker.run_until_idle()
        except DBAPIError as exc:
            logger.warning("deletion worker database error", extra={"sqlstate": sqlstate(exc)})
        sleep(poll_seconds)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="FDE account deletion worker (ADR-0009)")
    parser.add_argument("--once", action="store_true", help="process due jobs once and exit")
    args = parser.parse_args(argv)

    settings = WorkerSettings()  # values come from the environment / root .env
    configure_logging(settings.log_level)
    worker = AccountDeletionWorker(
        create_worker_engine(settings),
        SupabaseAuthAdminClient(settings.supabase_url, settings.supabase_service_role_key),
        lease_seconds=settings.lease_seconds,
    )
    if args.once:
        results = worker.run_until_idle()
        logger.info("deletion worker pass finished", extra={"jobs": len(results)})
        return 0
    run_forever(worker, settings.poll_seconds)
    return 0  # pragma: no cover  # run_forever only returns by raising


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
