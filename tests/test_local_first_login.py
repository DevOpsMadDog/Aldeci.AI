"""The local operator's setup window is not a permanent default account."""

import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

URL = "http://127.0.0.1:8000"
LOGIN = "/api/v1/auth/login"
SETUP = {"email": "admin", "password": "admin"}


@pytest.fixture
def setup(tmp_path, monkeypatch):
    # The router creates a relative data/audit.db on first import. Also replace
    # the sink explicitly when another test has already imported the router.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("FIXOPS_JWT_SECRET", secrets.token_urlsafe(48))
    monkeypatch.setenv("FIXOPS_API_TOKEN", secrets.token_urlsafe(48))
    monkeypatch.setenv("FIXOPS_USERS_DB", str(tmp_path / "users.db"))
    monkeypatch.setenv("FIXOPS_AIRGAP_MODE", "enforced")
    monkeypatch.setenv("FIXOPS_ALLOWED_ORIGINS", URL)
    monkeypatch.setenv("FIXOPS_DISABLE_RATE_LIMIT", "1")
    from apps.api import auth_router
    from core import first_admin
    from core.audit_logger import create_audit_logger
    from core.user_db import UserDB

    store = UserDB()
    monkeypatch.setattr(
        auth_router, "_auth_audit", create_audit_logger(tmp_path / "audit.db")
    )
    monkeypatch.setattr(auth_router, "_user_db", store)
    monkeypatch.setattr(auth_router, "_login_failures", {})
    app = FastAPI()
    app.include_router(auth_router.router)
    client = TestClient(
        app, base_url=URL, headers={"Origin": URL}, client=("127.0.0.1", 44000)
    )
    return client, store, first_admin


def test_first_login_no_session_until_replaced_then_single_use(setup):
    client, store, first = setup
    assert client.post(LOGIN, json=SETUP).status_code == 401
    first.prepare(store, "127.0.0.1")
    assert client.post(LOGIN, json=dict(SETUP, password="incorrect")).status_code == 401
    challenge = client.post(LOGIN, json=SETUP)
    assert challenge.status_code == 428 and "access_token" not in challenge.json()
    assert not challenge.cookies and store.count_users() == 0
    for invalid in ("admin", " " * 25, "a" * 73, "\u00e9" * 37):
        assert (
            client.post(LOGIN, json=dict(SETUP, new_password=invalid)).status_code
            == 422
        )
    password = secrets.token_urlsafe(32)
    result = client.post(LOGIN, json=dict(SETUP, new_password=password))
    assert result.status_code == 200
    identity = result.json()["user"]
    me = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": "Bearer " + result.json()["access_token"]},
    )
    assert me.status_code == 200 and me.json()["id"] == identity["id"]
    assert identity["role"] == identity["email"] == "admin"
    assert identity["org_id"] == "default"
    assert store.count_users() == 1 and first.provisioned(store, identity["id"])
    with closing(store._get_connection()) as db:
        assert (
            db.execute("SELECT verifier FROM local_first_login").fetchone()[0] is None
        )
    assert client.post(LOGIN, json=SETUP).status_code == 401
    assert (
        client.post(LOGIN, json=dict(SETUP, new_password=password)).status_code == 401
    )
    again = client.post(LOGIN, json=dict(SETUP, password=password))
    assert again.status_code == 200 and again.json()["user"] == identity
    with pytest.raises(ValueError, match="empty"):
        first.prepare(store, "127.0.0.1")
    store.delete_user(identity["id"])
    with pytest.raises(ValueError, match="completed"):
        first.prepare(store, "127.0.0.1")


@pytest.mark.parametrize(
    "case", ["origin", "host", "peer", "forwarded", "expired", "restart", "profile"]
)
def test_unavailable_outside_selected_local_window(setup, monkeypatch, case):
    client, store, first = setup
    first.prepare(store, "172.20.0.1" if case == "peer" else "127.0.0.1")
    headers = {}
    if case in ("origin", "host"):
        headers[case] = "elsewhere.example"
    elif case == "forwarded":
        headers["X-Forwarded-Proto"] = "https"
    elif case == "expired":
        with closing(store._get_connection()) as db, db:
            db.execute("UPDATE local_first_login SET expires=1")
    elif case == "restart":
        monkeypatch.setattr(first, "_STARTED", time.time() + 1)
    elif case == "profile":
        monkeypatch.delenv("FIXOPS_AIRGAP_MODE")
        with pytest.raises(ValueError, match="isolated"):
            first.prepare(store, "127.0.0.1")
    result = client.post(
        LOGIN, headers=headers, json=dict(SETUP, new_password=secrets.token_urlsafe(32))
    )
    assert result.status_code == 401 and store.count_users() == 0


@pytest.mark.parametrize("existing", ["admin", "other@example.org"])
def test_no_existing_account_can_be_claimed(setup, existing):
    from core.user_models import User, UserRole

    client, store, first = setup
    first.prepare(store, "127.0.0.1")
    password = secrets.token_urlsafe(24)
    user = User(
        "old-id",
        existing,
        store.hash_password(password),
        "Existing",
        "Account",
        UserRole.VIEWER,
    )
    store.create_user(user)
    assert (
        client.post(LOGIN, json=dict(SETUP, new_password=password)).status_code == 401
    )
    assert (
        store.count_users() == 1
        and store.get_user("old-id").password_hash == user.password_hash
    )
    response = client.post(LOGIN, json={"email": existing, "password": password})
    assert response.status_code == (401 if existing == "admin" else 200)


def test_first_login_can_only_be_consumed_once(setup):
    client, store, first = setup
    first.prepare(store, "127.0.0.1")
    passwords = [secrets.token_urlsafe(24) for _ in range(2)]

    def activate(password):
        return client.post(LOGIN, json=dict(SETUP, new_password=password)).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(activate, passwords))
    assert sorted(results) == [200, 401]
    assert store.count_users() == 1
    assert store.verify_password(
        passwords[results.index(200)], store.get_user_by_email("admin").password_hash
    )
