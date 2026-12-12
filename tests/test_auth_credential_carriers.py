"""A credential must authenticate regardless of which header carries it.

Found by hosting the UI behind a reverse proxy that strips ``X-API-Key`` and
forwards only ``Authorization``. The UI stores its login JWT in the API-key
slot, and both auth dependencies only decoded JWTs from ``Authorization`` and
only matched static/managed keys from ``X-API-Key``. Behind that proxy every
request 401'd; with the UI duplicating the value into both headers, the static
key arrived as a Bearer value and was rejected as a malformed JWT.

These tests pin the carrier-independence on both dependencies, and that a
forged token is still refused wherever it is placed.
"""

from __future__ import annotations

import time

import jwt
import pytest
from fastapi import Depends, FastAPI, Request
from fastapi.testclient import TestClient

SECRET = "x" * 48
TOKEN = "carrier-test-operator-token-value"


@pytest.fixture()
def configured(monkeypatch):
    monkeypatch.setenv("FIXOPS_API_TOKEN", TOKEN)
    monkeypatch.setenv("FIXOPS_JWT_SECRET", SECRET)
    monkeypatch.delenv("FIXOPS_AUTH_STRATEGY", raising=False)
    monkeypatch.delenv("FIXOPS_JWT_ISSUER", raising=False)
    return None


def _jwt(secret: str = SECRET) -> str:
    now = int(time.time())
    return jwt.encode(
        {"sub": "analyst@example.com", "role": "admin", "iat": now, "exp": now + 600},
        secret,
        algorithm="HS256",
    )


def _client(dep) -> TestClient:
    app = FastAPI()

    @app.get("/probe", dependencies=[Depends(dep)])
    async def probe(request: Request) -> dict:
        return {
            "reached": True,
            "tenant": getattr(request.state, "org_id", None),
            "role": getattr(request.state, "user_role", None),
        }

    return TestClient(app, raise_server_exceptions=False)


def _deps():
    from apps.api.auth_deps import api_key_auth, verify_api_key

    return [api_key_auth, verify_api_key]


@pytest.mark.parametrize("dep_index", [0, 1])
def test_jwt_in_x_api_key_is_accepted(configured, dep_index) -> None:
    client = _client(_deps()[dep_index])
    assert client.get("/probe", headers={"X-API-Key": _jwt()}).status_code == 200


@pytest.mark.parametrize("dep_index", [0, 1])
def test_forged_jwt_is_refused_in_either_header(configured, dep_index) -> None:
    client = _client(_deps()[dep_index])
    forged = _jwt("y" * 48)
    assert client.get("/probe", headers={"X-API-Key": forged}).status_code in (
        401,
        403,
    )
    assert client.get(
        "/probe", headers={"Authorization": f"Bearer {forged}"}
    ).status_code in (401, 403)


@pytest.mark.parametrize("dep_index", [0, 1])
def test_static_key_as_bearer_is_accepted(configured, dep_index) -> None:
    client = _client(_deps()[dep_index])
    ok = client.get("/probe", headers={"Authorization": f"Bearer {TOKEN}"})
    assert ok.status_code == 200
    bad = client.get("/probe", headers={"Authorization": "Bearer not-the-token"})
    assert bad.status_code in (401, 403)


@pytest.mark.parametrize("dep_index", [0, 1])
def test_valid_x_api_key_jwt_wins_over_injected_authorization(
    configured, dep_index
) -> None:
    client = _client(_deps()[dep_index])
    resp = client.get(
        "/probe",
        headers={"X-API-Key": _jwt(), "Authorization": "Bearer junk.injected.value"},
    )
    assert resp.status_code == 200


@pytest.mark.parametrize("dep_index", [0, 1])
def test_no_credential_is_refused(configured, dep_index) -> None:
    assert _client(_deps()[dep_index]).get("/probe").status_code == 401


@pytest.mark.parametrize("dep_index", [0, 1])
def test_managed_key_retains_tenant_and_role(
    configured, dep_index, tmp_path, monkeypatch
) -> None:
    from core.key_manager import KeyManager

    monkeypatch.setenv("FIXOPS_DATA_DIR", str(tmp_path))
    _, key = KeyManager().create_key("user", "integration", org_id="tenant-one")
    client = _client(_deps()[dep_index])
    response = client.get("/probe", headers={"Authorization": f"Bearer {key}"})
    assert response.status_code == 200
    assert response.json() == {
        "reached": True,
        "tenant": "tenant-one",
        "role": "viewer",
    }
    chosen = client.get(
        "/probe", headers={"X-API-Key": _jwt(), "Authorization": f"Bearer {key}"}
    )
    assert chosen.status_code == 200 and chosen.json()["role"] == "admin"


def test_jwt_only_strategy_accepts_standard_header(configured, monkeypatch):
    monkeypatch.setenv("FIXOPS_AUTH_STRATEGY", "jwt")
    client = _client(_deps()[1])
    assert (
        client.get("/probe", headers={"Authorization": f"Bearer {_jwt()}"}).status_code
        == 200
    )
