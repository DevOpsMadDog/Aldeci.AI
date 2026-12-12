"""Router-level tests for SCM anomaly endpoints — /api/v1/access-anomaly/scm-anomalies.

6 tests covering: POST record, GET list, GET filter by author/type, missing required fields.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    """Minimal app with only the access-anomaly router (full app build exceeded
    the 10s budget). Auth is overridden on the router's own dependency objects;
    enforcement is covered by the auth suites."""
    import apps.api.access_anomaly_router as _mod
    from core.access_anomaly_engine import AccessAnomalyEngine
    from fastapi import FastAPI

    tmp = tmp_path_factory.mktemp("scm_router")
    _mod._engine = AccessAnomalyEngine(db_path=str(tmp / "access_anomaly_scm_test.db"))
    app = FastAPI()
    app.include_router(_mod.router)
    for dep in _mod.router.dependencies:
        app.dependency_overrides[dep.dependency] = lambda: {
            "sub": "test",
            "org_id": ORG,
        }
    yield TestClient(app)
    _mod._engine = None


ORG = "org-scm-test"
AUTHOR = "dev@example.com"


class TestScmAnomalyPost:
    def test_record_scm_anomaly_returns_record(self, client):
        resp = client.post(
            "/api/v1/access-anomaly/scm-anomalies",
            json={
                "org_id": ORG,
                "author_email": AUTHOR,
                "anomaly_type": "off_hours",
                "evidence_json": {"commit_sha": "abc123", "hour": 3},
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["org_id"] == ORG
        assert data["author_email"] == AUTHOR
        assert data["anomaly_type"] == "off_hours"
        assert "id" in data
        assert data["evidence_json"]["commit_sha"] == "abc123"

    def test_record_scm_anomaly_no_evidence(self, client):
        resp = client.post(
            "/api/v1/access-anomaly/scm-anomalies",
            json={
                "org_id": ORG,
                "author_email": AUTHOR,
                "anomaly_type": "force_push",
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["anomaly_type"] == "force_push"

    def test_record_scm_anomaly_missing_author_returns_422(self, client):
        resp = client.post(
            "/api/v1/access-anomaly/scm-anomalies",
            json={
                "org_id": ORG,
                "author_email": "",
                "anomaly_type": "privilege_escalation",
            },
        )
        assert resp.status_code == 422


class TestScmAnomalyGet:
    def test_list_scm_anomalies_returns_list(self, client):
        # Seed one first
        client.post(
            "/api/v1/access-anomaly/scm-anomalies",
            json={
                "org_id": ORG,
                "author_email": "other@example.com",
                "anomaly_type": "bulk_rename",
            },
        )
        resp = client.get(
            "/api/v1/access-anomaly/scm-anomalies",
            params={"org_id": ORG},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert isinstance(data, list)
        assert len(data) >= 1

    def test_list_scm_anomalies_filter_by_author(self, client):
        resp = client.get(
            "/api/v1/access-anomaly/scm-anomalies",
            params={"org_id": ORG, "author_email": AUTHOR},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert all(row["author_email"] == AUTHOR for row in data)

    def test_list_scm_anomalies_filter_by_type(self, client):
        resp = client.get(
            "/api/v1/access-anomaly/scm-anomalies",
            params={"org_id": ORG, "anomaly_type": "off_hours"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert all(row["anomaly_type"] == "off_hours" for row in data)
