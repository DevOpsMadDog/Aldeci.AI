"""Smoke tests for GET/POST /api/v1/orgs/{org_id}/users — Multica #4128."""
from __future__ import annotations

import os
import sys
import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "suite-api"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "suite-core"))


@pytest.fixture
def client(tmp_path, monkeypatch, auth_headers):
    from apps.api import org_router
    from core.user_db import UserDB

    monkeypatch.setattr(
        org_router, "_user_db", UserDB(db_path=str(tmp_path / "users.db"))
    )
    app = FastAPI()
    app.include_router(org_router.router)
    with TestClient(app, headers=auth_headers) as test_client:
        yield test_client


# ── Smoke test 1: GET /api/v1/orgs/{org_id}/users returns 200 + items list ──


def test_list_org_users_returns_200(client):
    resp = client.get("/api/v1/orgs/smoke-org/users")
    assert resp.status_code == 200, f"Expected 200, got {resp.status_code}: {resp.text}"
    body = resp.json()
    assert "items" in body, f"Missing 'items' key: {body}"
    assert "total" in body, f"Missing 'total' key: {body}"
    assert isinstance(body["items"], list), "'items' must be a list"


# ── Smoke test 2: POST /api/v1/orgs/{org_id}/users creates user → 201 ──


def test_invite_org_user_returns_201(client):
    unique_email = f"invite-{uuid.uuid4().hex[:8]}@example.com"
    payload = {
        "email": unique_email,
        "role": "viewer",
        "first_name": "Test",
        "last_name": "Invitee",
    }
    resp = client.post("/api/v1/orgs/smoke-org/users", json=payload)
    assert resp.status_code == 201, f"Expected 201, got {resp.status_code}: {resp.text}"
    body = resp.json()
    assert body.get("email") == unique_email, f"Email mismatch: {body}"
    assert body.get("role") == "viewer", f"Role mismatch: {body}"
    assert "id" in body, f"Missing 'id' in response: {body}"
