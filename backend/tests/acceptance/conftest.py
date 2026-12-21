"""Acceptance-suite wiring: the integration fixtures, and the ``integration`` marker."""

from __future__ import annotations

import pytest

from tests.integration.conftest import (  # noqa: F401  # re-exported fixtures
    admin_conn,
    api_conn,
    clean_profiles,
    migrated,
    migrator_conn,
)


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if "tests/acceptance" in item.nodeid.replace("\\", "/"):
            item.add_marker(pytest.mark.integration)
            item.add_marker(pytest.mark.acceptance)
