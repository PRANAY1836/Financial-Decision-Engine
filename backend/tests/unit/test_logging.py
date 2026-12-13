from __future__ import annotations

import json
import logging

from app.core.logging import REDACTED, JsonFormatter, redact, redact_headers, request_id_ctx


def _format(record: logging.LogRecord) -> dict[str, object]:
    parsed = json.loads(JsonFormatter().format(record))
    assert isinstance(parsed, dict)
    return parsed


def test_json_log_line_includes_request_id_from_context() -> None:
    token = request_id_ctx.set("req-abc-12345")
    try:
        record = logging.LogRecord(
            "app.test", logging.INFO, __file__, 1, "hello %s", ("world",), None
        )
        line = _format(record)
    finally:
        request_id_ctx.reset(token)
    assert line["message"] == "hello world"
    assert line["level"] == "INFO"
    assert line["request_id"] == "req-abc-12345"


def test_secrets_are_redacted_from_message_and_extras() -> None:
    record = logging.LogRecord(
        "app.test",
        logging.INFO,
        __file__,
        1,
        "connecting to postgresql+psycopg://fde_api_role:hunter2@db:5432/fde with password=s3cr3t",
        None,
        None,
    )
    record.authorization = "Bearer eyJhbGciOi.payload.sig"
    record.context = {"api_key": "abc", "nested": {"service_role_key": "xyz"}, "ok": 1}
    text = json.dumps(_format(record))
    for secret in ("hunter2", "s3cr3t", "eyJhbGciOi", '"abc"', "xyz"):
        assert secret not in text
    assert "fde_api_role" in text  # user names are kept for diagnostics


def test_redact_headers() -> None:
    headers = {
        "Authorization": "Bearer tok",
        "Cookie": "sb=1",
        "X-Request-ID": "r-12345678",
        "apikey": "anon",
    }
    assert redact_headers(headers) == {
        "Authorization": REDACTED,
        "Cookie": REDACTED,
        "X-Request-ID": "r-12345678",
        "apikey": REDACTED,
    }


def test_redact_keeps_non_sensitive_values() -> None:
    assert redact({"status": 200, "path": "/api/v1/health", "flag": True}) == {
        "status": 200,
        "path": "/api/v1/health",
        "flag": True,
    }


def test_uvicorn_color_message_is_not_emitted() -> None:
    record = logging.LogRecord(
        "uvicorn.error", logging.INFO, __file__, 1, "Uvicorn running", None, None
    )
    record.color_message = "\x1b[1mUvicorn running\x1b[0m"
    assert "color_message" not in _format(record)
