from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.errors import AppError, error_body
from app.main import create_app
from tests.conftest import make_settings


def _assert_envelope(body: object, code: str) -> dict[str, object]:
    assert isinstance(body, dict)
    assert set(body) == {"error"}
    error = body["error"]
    assert isinstance(error, dict)
    assert set(error) == {"code", "message", "details", "request_id"}
    assert error["code"] == code
    assert isinstance(error["message"], str)
    assert error["message"]
    return error


@pytest.fixture
def client() -> Iterator[TestClient]:
    app: FastAPI = create_app(make_settings())

    @app.get("/api/v1/_test/app-error")
    def raise_app_error() -> None:
        raise AppError(409, "CONFLICT_EXAMPLE", "Example conflict.", {"field": "x"})

    @app.get("/api/v1/_test/boom")
    def boom() -> None:
        raise RuntimeError("secret internals: postgresql://u:hunter2@db/x")

    @app.get("/api/v1/_test/items/{item_id}")
    def item(item_id: int) -> dict[str, int]:
        return {"item_id": item_id}

    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


def test_error_body_shape() -> None:
    assert error_body("CODE", "Message.", None, "rid-12345678") == {
        "error": {
            "code": "CODE",
            "message": "Message.",
            "details": None,
            "request_id": "rid-12345678",
        }
    }


def test_app_error_uses_envelope_and_request_id(client: TestClient) -> None:
    response = client.get("/api/v1/_test/app-error", headers={"X-Request-ID": "test-req-0001"})
    assert response.status_code == 409
    error = _assert_envelope(response.json(), "CONFLICT_EXAMPLE")
    assert error["details"] == {"field": "x"}
    assert error["request_id"] == "test-req-0001"
    assert response.headers["X-Request-ID"] == "test-req-0001"


def test_unknown_route_returns_not_found_envelope(client: TestClient) -> None:
    response = client.get("/api/v1/does-not-exist")
    assert response.status_code == 404
    error = _assert_envelope(response.json(), "NOT_FOUND")
    assert error["request_id"] == response.headers["X-Request-ID"]


def test_method_not_allowed_envelope(client: TestClient) -> None:
    response = client.post("/api/v1/health")
    assert response.status_code == 405
    _assert_envelope(response.json(), "METHOD_NOT_ALLOWED")


def test_validation_error_envelope_does_not_echo_input(client: TestClient) -> None:
    response = client.get("/api/v1/_test/items/not-a-number")
    assert response.status_code == 422
    error = _assert_envelope(response.json(), "VALIDATION_ERROR")
    details = error["details"]
    assert isinstance(details, list)
    assert details
    assert details[0]["loc"] == ["path", "item_id"]
    assert "not-a-number" not in response.text


def test_unhandled_exception_returns_generic_500_envelope(client: TestClient) -> None:
    response = client.get("/api/v1/_test/boom")
    assert response.status_code == 500
    error = _assert_envelope(response.json(), "INTERNAL_ERROR")
    assert error["request_id"] == response.headers["X-Request-ID"]
    assert "hunter2" not in response.text
    assert "secret internals" not in response.text


def test_invalid_incoming_request_id_is_replaced(client: TestClient) -> None:
    response = client.get("/api/v1/does-not-exist", headers={"X-Request-ID": "bad id\r\nx"})
    rid = response.headers["X-Request-ID"]
    assert rid != "bad id\r\nx"
    assert len(rid) == 36  # uuid4
