"""Acceptance criterion 4: /api/v1/health against real PostgreSQL 16."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url

from app.main import create_app
from tests.conftest import UNREACHABLE_DATABASE_URL, make_settings


def test_health_ok_with_live_database_as_api_role(db_env: dict[str, str]) -> None:
    settings = make_settings(DATABASE_URL=db_env["DATABASE_URL"])
    assert settings.sqlalchemy_url.username == "fde_api_role"

    with TestClient(create_app(settings)) as client:
        response = client.get("/api/v1/health", headers={"Origin": "http://localhost:5173"})

    assert response.status_code == 200
    request_id = response.headers["X-Request-ID"]
    assert response.json() == {
        "status": "ok",
        "database": "connected",
        "environment": "test",
        "request_id": request_id,
    }
    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"


@pytest.mark.parametrize(
    "database_url",
    [
        pytest.param(UNREACHABLE_DATABASE_URL, id="unreachable-port"),
        pytest.param("wrong-password", id="wrong-password"),
    ],
)
def test_health_returns_503_envelope_when_database_unavailable(
    db_env: dict[str, str], database_url: str
) -> None:
    if database_url == "wrong-password":
        real = make_url(db_env["DATABASE_URL"])
        database_url = real.set(password="definitely-wrong").render_as_string(hide_password=False)

    with TestClient(create_app(make_settings(DATABASE_URL=database_url))) as client:
        response = client.get("/api/v1/health", headers={"X-Request-ID": "health-down-0001"})

    assert response.status_code == 503
    assert response.headers["X-Request-ID"] == "health-down-0001"
    assert response.json() == {
        "error": {
            "code": "DATABASE_UNAVAILABLE",
            "message": "Database connectivity check failed.",
            "details": None,
            "request_id": "health-down-0001",
        }
    }
    assert "definitely-wrong" not in response.text
    assert "not-a-real-password" not in response.text
