from __future__ import annotations

from fastapi.testclient import TestClient


def test_preflight_from_allowed_origin_is_accepted(unit_client: TestClient) -> None:
    response = unit_client.options(
        "/api/v1/health",
        headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "GET"},
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert response.headers["access-control-allow-origin"] != "*"
    assert "access-control-allow-credentials" not in response.headers
    assert "X-Request-ID" in response.headers


def test_preflight_from_unknown_origin_is_rejected(unit_client: TestClient) -> None:
    response = unit_client.options(
        "/api/v1/health",
        headers={"Origin": "https://evil.example.com", "Access-Control-Request-Method": "GET"},
    )
    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers


def test_simple_request_from_unknown_origin_gets_no_cors_header(unit_client: TestClient) -> None:
    response = unit_client.get(
        "/api/v1/does-not-exist", headers={"Origin": "https://evil.example.com"}
    )
    assert "access-control-allow-origin" not in response.headers
