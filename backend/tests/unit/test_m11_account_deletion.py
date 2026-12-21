"""Milestone 11 pure logic: deletion request schemas and the worker's Auth client/settings."""

from __future__ import annotations

import io
import urllib.error
import urllib.request
import uuid
from typing import Any

import pytest
from pydantic import SecretStr, ValidationError

from app.api.v1.schemas.account_deletion import DeletionRequestCreate
from app.core.config import Settings
from app.workers import account_deletion as worker_module
from app.workers.account_deletion import (
    ERROR_SUMMARY_MAX_CHARS,
    SupabaseAuthAdminClient,
    WorkerSettings,
    clean_summary,
)

USER = uuid.UUID("11111111-2222-3333-4444-555555555555")
SERVICE_KEY = "test-service-role-key-not-real"


# --- request schema ---------------------------------------------------------------------------


def test_confirm_phrase_must_be_exactly_delete() -> None:
    assert (
        DeletionRequestCreate.model_validate({"confirm_phrase": "DELETE"}).confirm_phrase
        == "DELETE"
    )
    for body in (
        {},
        {"confirm_phrase": "delete"},
        {"confirm_phrase": "DELETE "},
        {"confirm_phrase": 1},
    ):
        with pytest.raises(ValidationError):
            DeletionRequestCreate.model_validate(body)


def test_unknown_fields_are_forbidden() -> None:
    with pytest.raises(ValidationError):
        DeletionRequestCreate.model_validate({"confirm_phrase": "DELETE", "user_id": str(USER)})


# --- error summaries --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, None),
        ("", None),
        ("  \x00\n ", None),
        ("user_not_found", "user_not_found"),
        ("bad\x00byte\nnext\tline", "bad byte next line"),
        ("é unicode", "unicode"),
    ],
)
def test_clean_summary(raw: str | None, expected: str | None) -> None:
    assert clean_summary(raw) == expected


def test_clean_summary_is_bounded() -> None:
    cleaned = clean_summary("x" * 1000)
    assert cleaned is not None
    assert len(cleaned) == ERROR_SUMMARY_MAX_CHARS


# --- Supabase Auth admin client ---------------------------------------------------------------


class FakeResponse:
    def __init__(self, status: int) -> None:
        self.status = status

    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *_: object) -> None:
        return None


def client() -> SupabaseAuthAdminClient:
    return SupabaseAuthAdminClient("https://project.supabase.invalid/", SecretStr(SERVICE_KEY))


def test_delete_sends_the_admin_request(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def fake_urlopen(request: urllib.request.Request, timeout: float) -> FakeResponse:
        seen.update(
            url=request.full_url,
            method=request.get_method(),
            headers=dict(request.header_items()),
            timeout=timeout,
        )
        return FakeResponse(200)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    result = client().delete_user(USER)
    assert (result.http_status, result.error_summary) == (200, None)
    assert seen["url"] == f"https://project.supabase.invalid/auth/v1/admin/users/{USER}"
    assert seen["method"] == "DELETE"
    assert seen["headers"]["Apikey"] == SERVICE_KEY
    assert seen["headers"]["Authorization"] == f"Bearer {SERVICE_KEY}"
    assert seen["timeout"] == worker_module.AUTH_DELETE_TIMEOUT_SECONDS


@pytest.mark.parametrize(
    ("status", "body", "summary"),
    [
        (
            404,
            b'{"code": 404, "error_code": "user_not_found", "msg": "User not found"}',
            "user_not_found",
        ),
        (401, b'{"message": "Invalid API key: secret-abc"}', None),
        (500, b"<html>oops</html>", None),
        (429, b'{"error_code": "over rate limit; token=abc"}', None),
    ],
)
def test_http_errors_return_status_and_only_a_safe_code(
    monkeypatch: pytest.MonkeyPatch, status: int, body: bytes, summary: str | None
) -> None:
    def fake_urlopen(request: urllib.request.Request, timeout: float) -> FakeResponse:
        raise urllib.error.HTTPError(request.full_url, status, "err", {}, io.BytesIO(body))  # type: ignore[arg-type]

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    result = client().delete_user(USER)
    assert (result.http_status, result.error_summary) == (status, summary)


def test_transport_errors_have_no_status(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_urlopen(request: urllib.request.Request, timeout: float) -> FakeResponse:
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    result = client().delete_user(USER)
    assert result.http_status is None
    assert result.error_summary == "transport error (URLError)"


# --- settings isolation -----------------------------------------------------------------------

WORKER_ENV = {
    "WORKER_DATABASE_URL": "postgresql://fde_deletion_worker:pw-not-real@db.invalid:5432/fde",
    "SUPABASE_URL": "https://project.supabase.invalid",
    "SUPABASE_SERVICE_ROLE_KEY": SERVICE_KEY,
}


def worker_settings(**overrides: str) -> WorkerSettings:
    values: dict[str, Any] = {**WORKER_ENV, **overrides}
    return WorkerSettings.model_validate(values)


def test_worker_settings_load_and_hide_secrets() -> None:
    settings = worker_settings()
    assert settings.worker_database_url.get_secret_value().startswith("postgresql+psycopg://")
    assert SERVICE_KEY not in repr(settings)
    assert "pw-not-real" not in repr(settings)
    assert (settings.lease_seconds, settings.poll_seconds) == (60, 10)


@pytest.mark.parametrize(
    "overrides",
    [
        {"SUPABASE_SERVICE_ROLE_KEY": "  "},
        {"WORKER_DATABASE_URL": "sqlite:///x.db"},
        {"SUPABASE_URL": "http://project.supabase.invalid"},
        {"DELETION_WORKER_LEASE_SECONDS": "5"},
    ],
)
def test_worker_settings_fail_closed(overrides: dict[str, str]) -> None:
    with pytest.raises(ValidationError) as exc:
        worker_settings(**overrides)
    assert SERVICE_KEY not in str(exc.value)
    assert "pw-not-real" not in str(exc.value)


def test_api_settings_never_carry_worker_secrets() -> None:
    fields = set(Settings.model_fields)
    aliases = {str(f.validation_alias) for f in Settings.model_fields.values()}
    assert not {"supabase_service_role_key", "worker_database_url"} & fields
    assert (
        not {"SUPABASE_SERVICE_ROLE_KEY", "WORKER_DATABASE_URL", "OPERATOR_DATABASE_URL"} & aliases
    )
