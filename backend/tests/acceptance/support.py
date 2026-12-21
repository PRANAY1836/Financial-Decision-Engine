"""Fixtures-free helpers shared by the acceptance tests (Milestone 12)."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import Connection, text

from tests.integration.helpers import bearer
from tests.jwt_factory import SigningKey

NOW = datetime(2026, 3, 15, 6, 0, tzinfo=UTC)  # d0 = 2026-03-15 in Asia/Kolkata
D0 = date(2026, 3, 15)
REPLAYED = "Idempotency-Replayed"


def day(offset: int) -> str:
    return str(D0 + timedelta(days=offset))


class User:
    """One authenticated caller of the real API."""

    def __init__(self, client: TestClient, key: SigningKey) -> None:
        self.id = str(uuid.uuid4())
        self._client = client
        self.headers = bearer(key, self.id)

    def request(
        self,
        method: str,
        path: str,
        body: Any = None,
        *,
        idem: str | None = None,
        headers: dict[str, str] | None = None,
        **kwargs: Any,
    ) -> Any:
        extra = {"Idempotency-Key": idem} if idem else {}
        return self._client.request(
            method,
            f"/api/v1{path}",
            headers={**self.headers, **extra, **(headers or {})},
            json=body,
            **kwargs,
        )

    def ok(self, method: str, path: str, body: Any = None, status: int = 200, **kw: Any) -> Any:
        response = self.request(method, path, body, **kw)
        assert response.status_code == status, response.text
        return response.json()

    def get(self, path: str, **params: Any) -> Any:
        return self.request("GET", path, params=params or None)

    def post(self, path: str, body: Any = None, **kw: Any) -> Any:
        return self.request("POST", path, body, **kw)

    def put(self, path: str, body: Any) -> Any:
        return self.request("PUT", path, body)

    def patch(self, path: str, body: Any) -> Any:
        return self.request("PATCH", path, body)

    def sts(self, **params: Any) -> Any:
        return self.ok("GET", "/sts", params=params or None)

    def alerts(self, **params: Any) -> Any:
        return self.ok("GET", "/alerts", params=params or None)

    def evaluate(self, body: dict[str, Any]) -> Any:
        return self.ok("POST", "/simulator/evaluate", body)

    def account(self, name: str = "Bank", account_type: str = "BANK_SAVINGS") -> str:
        body = {"name": name, "account_type": account_type}
        return str(self.ok("POST", "/accounts", body, 201)["id"])

    def category(self, name: str, kind: str = "EXPENSE") -> str:
        return str(self.ok("POST", "/categories", {"name": name, "kind": kind}, 201)["id"])

    def snapshot(self, account_id: str, balance: str, mode: str, on: str, **extra: Any) -> str:
        body = {"balance_inr": balance, "boundary_mode": mode, "snapshot_date": on, **extra}
        return str(self.ok("POST", f"/accounts/{account_id}/snapshots", body, 201)["id"])

    def txn(
        self, account_id: str, amount: str = "100.00", on: str = "2026-03-14", **extra: Any
    ) -> str:
        body: dict[str, Any] = {
            "account_id": account_id,
            "txn_type": "EXPENSE",
            "amount_inr": amount,
            "txn_date": on,
            "merchant_or_title": "Shop",
            **extra,
        }
        return str(self.ok("POST", "/transactions", body, 201)["id"])

    def occurrence(
        self, account_id: str, title: str, kind: str, on: str, amount: str, **extra: Any
    ) -> str:
        body = {
            "account_id": account_id,
            "title": title,
            "occurrence_type": kind,
            "expected_date": on,
            "expected_amount_inr": amount,
            **extra,
        }
        return str(self.ok("POST", "/occurrences", body, 201)["id"])

    def budget(self, category_id: str, month: str, limit: str) -> Any:
        return self.ok("PUT", f"/budgets/{category_id}/{month}", {"limit_inr": limit})

    def preview(
        self, account_id: str, content: bytes | str, *, content_type: str = "text/csv"
    ) -> Any:
        data = content.encode("utf-8") if isinstance(content, str) else content
        return self._client.post(
            "/api/v1/imports/csv/preview",
            params={"account_id": account_id, "filename": "statement.csv"},
            content=data,
            headers={**self.headers, "Content-Type": content_type},
        )


def assert_error(response: Any, status: int, code: str) -> None:
    assert response.status_code == status, response.text
    body = response.json()
    assert body["error"]["code"] == code
    assert set(body["error"]) == {"code", "message", "details", "request_id"}


def count(admin_conn: Connection, table: str, user_id: str) -> int:
    admin_conn.rollback()
    statement = text(f"SELECT count(*) FROM app.{table} WHERE user_id = :u")  # noqa: S608
    value = int(admin_conn.execute(statement, {"u": user_id}).scalar_one())
    admin_conn.rollback()
    return value


def admin_exec(admin_conn: Connection, sql: str, **params: Any) -> None:
    admin_conn.rollback()
    admin_conn.execute(text(sql), params)
    admin_conn.commit()


def facts(alert: dict[str, Any]) -> dict[str, Any]:
    return {item["key"]: item["value"] for item in alert["evidence"]}


def by_key(body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {alert["alert_key"]: alert for alert in body["alerts"]}


def troughs(curve: list[dict[str, Any]], on: str) -> tuple[str, str]:
    point = next(p for p in curve if p["date"] == on)
    return point["trough_liquid_inr"], point["trough_unencumbered_inr"]
