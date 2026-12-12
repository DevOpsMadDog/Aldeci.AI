"""
Tests for analytics API endpoints.
"""

import sqlite3
from contextlib import closing

import pytest
from core.analytics_db import AnalyticsDB
from core.analytics_models import (
    Decision,
    DecisionOutcome,
    Finding,
    FindingSeverity,
    FindingStatus,
)


@pytest.fixture
def client(api_token, auth_headers, monkeypatch, tmp_path):
    """Use the production analytics scope checks and tenant middleware."""
    from fastapi import Depends, FastAPI
    from fastapi.testclient import TestClient

    monkeypatch.setenv("FIXOPS_API_TOKEN", api_token)
    monkeypatch.setenv("FIXOPS_DATA_DIR", str(tmp_path))
    monkeypatch.chdir(tmp_path)

    from apps.api.analytics_router import router
    from apps.api.auth_deps import require_scope, verify_api_key
    from apps.api.body_tenant_guard import BodyTenantGuard
    from apps.api.org_middleware import OrgIdMiddleware

    # Match app.py middleware order and sub_apps/platform_app.py registration.
    app = FastAPI()
    app.add_middleware(BodyTenantGuard)
    app.add_middleware(OrgIdMiddleware)
    app.include_router(
        router,
        dependencies=[Depends(verify_api_key), Depends(require_scope("read:findings"))],
    )
    with TestClient(app, headers=auth_headers) as client:
        yield client


@pytest.fixture
def db(tmp_path):
    """Create test database."""
    return AnalyticsDB(db_path=str(tmp_path / "analytics.db"))


def test_dashboard_overview_empty(client, db, monkeypatch):
    """Test dashboard overview with empty database."""
    monkeypatch.setattr("apps.api.analytics_router.db", db)

    response = client.get("/api/v1/analytics/dashboard/overview?org_id=test-org")
    assert response.status_code == 200
    data = response.json()
    assert data["total_findings"] == 0
    assert data["open_findings"] == 0


def test_create_finding(client, db, monkeypatch):
    """Test creating a new finding."""
    monkeypatch.setattr("apps.api.analytics_router.db", db)

    finding_data = {
        "org_id": "test-org",
        "rule_id": "SAST-001",
        "severity": "high",
        "status": "open",
        "title": "SQL Injection Vulnerability",
        "description": "Potential SQL injection in user input",
        "source": "SAST",
        "cve_id": "CVE-2024-1234",
        "cvss_score": 8.5,
        "exploitable": True,
    }

    response = client.post("/api/v1/analytics/findings", json=finding_data)
    assert response.status_code == 201
    data = response.json()
    assert data["rule_id"] == "SAST-001"
    assert data["severity"] == "high"
    assert data["title"] == "SQL Injection Vulnerability"


def test_list_findings(client):
    """The list endpoint pages stored rows, not the legacy AnalyticsDB."""
    from core.security_findings_engine import SecurityFindingsEngine

    store = SecurityFindingsEngine()
    with closing(sqlite3.connect(store.db_path)) as conn, conn:
        conn.executemany(
            """INSERT INTO security_findings
               (id, org_id, title, severity, status, source_tool, asset_id)
               VALUES (?, ?, ?, 'high', 'open', 'SAST', 'app-1')""",
            [
                ("f-1", "default", "Test Finding"),
                ("f-2", "other-org", "Other Finding"),
            ],
        )

    response = client.get("/api/v1/analytics/findings")
    assert response.status_code == 200
    data = response.json()
    assert response.headers["X-Total-Count"] == "1"
    assert data["total"] == 1
    assert data["limit"] == 50
    assert data["offset"] == 0
    assert len(data["items"]) == 1
    item = data["items"][0]
    assert item["id"] == "f-1"
    assert item["title"] == "Test Finding"
    assert item["severity"] == "high"
    assert item["status"] == "open"
    assert item["scanner"] == "SAST"
    assert item["app_id"] == "app-1"

    page = client.get("/api/v1/analytics/findings?limit=1&offset=1")
    assert page.status_code == 200
    assert page.headers["X-Total-Count"] == "1"
    assert page.json() == {"items": [], "total": 1, "limit": 1, "offset": 1}


def test_get_finding(client, db, monkeypatch):
    """Test getting finding by ID."""
    monkeypatch.setattr("apps.api.analytics_router.db", db)

    finding = Finding(
        id="",
        application_id="app-1",
        service_id="svc-1",
        rule_id="SAST-001",
        severity=FindingSeverity.HIGH,
        status=FindingStatus.OPEN,
        title="Test Finding",
        description="Test description",
        source="SAST",
    )
    created = db.create_finding(finding)

    response = client.get(f"/api/v1/analytics/findings/{created.id}")
    assert response.status_code == 200
    data = response.json()
    assert data["id"] == created.id
    assert data["title"] == "Test Finding"


def test_get_finding_not_found(client, db, monkeypatch):
    """Test getting non-existent finding."""
    monkeypatch.setattr("apps.api.analytics_router.db", db)

    response = client.get("/api/v1/analytics/findings/nonexistent-id")
    assert response.status_code == 404


def test_update_finding(client, db, monkeypatch):
    """Test updating finding status."""
    monkeypatch.setattr("apps.api.analytics_router.db", db)

    finding = Finding(
        id="",
        application_id="app-1",
        service_id="svc-1",
        rule_id="SAST-001",
        severity=FindingSeverity.HIGH,
        status=FindingStatus.OPEN,
        title="Test Finding",
        description="Test description",
        source="SAST",
    )
    created = db.create_finding(finding)

    update_data = {"status": "resolved"}

    response = client.put(f"/api/v1/analytics/findings/{created.id}", json=update_data)
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "resolved"
    assert data["resolved_at"] is not None


def test_create_decision(client, db, monkeypatch):
    """Test creating a decision."""
    monkeypatch.setattr("apps.api.analytics_router.db", db)

    finding = Finding(
        id="",
        application_id="app-1",
        service_id="svc-1",
        rule_id="SAST-001",
        severity=FindingSeverity.HIGH,
        status=FindingStatus.OPEN,
        title="Test Finding",
        description="Test description",
        source="SAST",
    )
    created_finding = db.create_finding(finding)

    decision_data = {
        "finding_id": created_finding.id,
        "outcome": "block",
        "confidence": 0.95,
        "reasoning": "High severity with active exploitation",
        "llm_votes": {"gpt4": "block", "claude": "block"},
    }

    response = client.post("/api/v1/analytics/decisions", json=decision_data)
    assert response.status_code == 201
    data = response.json()
    assert data["outcome"] == "block"
    assert data["confidence"] == 0.95


def test_list_decisions(client, db, monkeypatch):
    """Test listing decisions."""
    monkeypatch.setattr("apps.api.analytics_router.db", db)

    finding = Finding(
        id="",
        application_id="app-1",
        service_id="svc-1",
        rule_id="SAST-001",
        severity=FindingSeverity.HIGH,
        status=FindingStatus.OPEN,
        title="Test Finding",
        description="Test description",
        source="SAST",
    )
    created_finding = db.create_finding(finding)

    decision = Decision(
        id="",
        finding_id=created_finding.id,
        outcome=DecisionOutcome.BLOCK,
        confidence=0.95,
        reasoning="Test reasoning",
    )
    db.create_decision(decision)

    response = client.get("/api/v1/analytics/decisions")
    assert response.status_code == 200
    data = response.json()
    assert len(data) == 1
    assert data[0]["outcome"] == "block"


def test_get_top_risks(client, db, monkeypatch):
    """Test getting top risks."""
    monkeypatch.setattr("apps.api.analytics_router.db", db)

    created = []
    for i in range(5):
        finding = Finding(
            id="",
            org_id="test-org",
            application_id="app-1",
            service_id="svc-1",
            rule_id=f"SAST-{i:03d}",
            severity=FindingSeverity.CRITICAL if i < 2 else FindingSeverity.HIGH,
            status=FindingStatus.OPEN,
            title=f"Finding {i}",
            description="Test description",
            source="SAST",
            exploitable=i < 3,
            cvss_score=9.0 - i,
        )
        created.append(db.create_finding(finding))

    response = client.get(
        "/api/v1/analytics/dashboard/top-risks?org_id=test-org&limit=3"
    )
    assert response.status_code == 200
    data = response.json()
    assert len(data["risks"]) == 3
    assert data["org_id"] == "test-org"
    assert data["total"] == 3
    assert data["risks"] == [finding.to_dict() for finding in created[:3]]


def test_get_mttr(client, db, monkeypatch):
    """Test getting MTTR metrics."""
    monkeypatch.setattr("apps.api.analytics_router.db", db)

    response = client.get("/api/v1/analytics/mttr")
    assert response.status_code == 200
    data = response.json()
    assert data["mttr_hours"] is None


def test_get_coverage(client, db, monkeypatch):
    """Test getting coverage metrics."""
    monkeypatch.setattr("apps.api.analytics_router.db", db)

    finding = Finding(
        id="",
        application_id="app-1",
        service_id="svc-1",
        rule_id="SAST-001",
        severity=FindingSeverity.HIGH,
        status=FindingStatus.OPEN,
        title="Test Finding",
        description="Test description",
        source="SAST",
    )
    db.create_finding(finding)

    response = client.get("/api/v1/analytics/coverage")
    assert response.status_code == 200
    data = response.json()
    assert data["total_findings"] == 1
    assert data["scanned_applications"] == 1


def test_get_roi(client, db, monkeypatch):
    """Test getting ROI calculations."""
    monkeypatch.setattr("apps.api.analytics_router.db", db)

    response = client.get("/api/v1/analytics/roi")
    assert response.status_code == 200
    data = response.json()
    assert "total_findings" in data
    assert "estimated_prevented_cost" in data


def test_get_noise_reduction(client, db, monkeypatch):
    """Test getting noise reduction metrics."""
    monkeypatch.setattr("apps.api.analytics_router.db", db)

    response = client.get("/api/v1/analytics/noise-reduction")
    assert response.status_code == 200
    data = response.json()
    assert "noise_reduction_percentage" in data


def test_custom_query_findings(client, db, monkeypatch):
    """Test custom query for findings."""
    monkeypatch.setattr("apps.api.analytics_router.db", db)

    query = {"type": "findings", "filters": {"severity": "high", "limit": 10}}

    response = client.post("/api/v1/analytics/custom-query", json=query)
    assert response.status_code == 200
    data = response.json()
    assert "results" in data
    assert "count" in data


def test_export_analytics(client, db, monkeypatch):
    """Test exporting analytics data."""
    monkeypatch.setattr("apps.api.analytics_router.db", db)

    response = client.get("/api/v1/analytics/export?format=json&data_type=findings")
    assert response.status_code == 200
    data = response.json()
    assert "data" in data
    assert data["format"] == "json"
