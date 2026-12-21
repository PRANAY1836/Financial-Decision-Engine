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


def test_preflight_allows_the_idempotency_key_header(unit_client: TestClient) -> None:
    response = unit_client.options(
        "/api/v1/transactions",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization, content-type, idempotency-key",
        },
    )
    assert response.status_code == 200
    allowed = response.headers["access-control-allow-headers"].lower()
    assert "idempotency-key" in allowed


def test_replay_header_is_exposed_to_the_browser(unit_client: TestClient) -> None:
    response = unit_client.get("/api/v1/health", headers={"Origin": "http://localhost:5173"})
    exposed = response.headers["access-control-expose-headers"].lower()
    assert "idempotency-replayed" in exposed
    assert "x-request-id" in exposed
