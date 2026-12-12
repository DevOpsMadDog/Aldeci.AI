"""Tests for the AbuseIPDB GET / capability summary endpoint.

Contract (no mocks shown to users): the summary reports whether an API key is
configured and how many lookups are cached -- ``unavailable`` without a key,
``empty`` with a key but no cache, ``ok`` otherwise. It never invents data.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


@pytest.fixture()
def client():
    from apps.api import abuseipdb_router as mod

    app = FastAPI()
    app.include_router(mod.router)
    # Override whatever auth callable the router was built with; conftest may
    # reload apps.api.auth_deps, so don't rely on importing it here.
    for dep in mod.router.dependencies:
        app.dependency_overrides[dep.dependency] = lambda: None
    return TestClient(app, raise_server_exceptions=False)


def _engine(key: bool, cache: int) -> MagicMock:
    eng = MagicMock()
    eng.api_key_present.return_value = key
    eng.cache_size.return_value = cache
    return eng


def _get(client, eng):
    with patch("apps.api.abuseipdb_router._engine", return_value=eng):
        return client.get("/api/v1/abuseipdb/")


def test_status_200(client):
    assert _get(client, _engine(True, 5)).status_code == 200


def test_unavailable_without_api_key(client):
    data = _get(client, _engine(False, 0)).json()
    assert data["status"] == "unavailable"
    assert data["api_key_present"] is False


def test_empty_with_key_and_no_cache(client):
    data = _get(client, _engine(True, 0)).json()
    assert data["status"] == "empty"
    assert data["cache_size"] == 0


def test_ok_with_key_and_cache(client):
    data = _get(client, _engine(True, 42)).json()
    assert data["status"] == "ok"
    assert data["cache_size"] == 42
    assert data["service"] == "AbuseIPDB"
    assert "/v2/check" in data["endpoints"]
