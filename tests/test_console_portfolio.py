"""Exercise the actual SQLite-backed open portfolio through its HTTP contract."""

from contextlib import closing

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

PATH = "/api/v1/findings/console/open"


@pytest.fixture
def client(monkeypatch, tmp_path):
    from apps.api import findings_wave_b_router as wave
    from core.security_findings_engine import SecurityFindingsEngine

    engine = SecurityFindingsEngine(db_path=str(tmp_path / "findings.db"))
    monkeypatch.setitem(wave._engines, "findings", engine)
    monkeypatch.setenv("FIXOPS_API_TOKEN", "local-portfolio-test")
    with closing(engine._conn()) as db, db:
        db.executemany(
            """INSERT INTO security_findings
            (id, org_id, asset_id, severity, status, title, exploitability, exploitability_confidence)
            VALUES (?, 'alpha', 'billing', 'high', 'open', ?, 'insufficient_evidence', 'none')""",
            [(f"item-{i:03}", f"Report {i}") for i in range(501)],
        )
        db.executescript(
            """INSERT INTO security_findings
            (id,org_id,asset_id,severity,status,exploitability,exploitability_confidence)
            VALUES ('z','alpha','portal','critical','open','watch','measured'),
                   ('closed','alpha','billing','low','resolved','',''),
                   ('other','beta','other','medium','open','','');"""
        )
    app = FastAPI()
    app.include_router(wave.router)
    return TestClient(
        app, headers={"X-API-Key": "local-portfolio-test", "X-Org-ID": "alpha"}
    )


def test_full_scope_counts_and_last_page(client):
    result = client.get(PATH, params={"limit": 25, "offset": 500})
    assert result.status_code == 200
    page = result.json()
    assert page["total"] == 502 and len(page["findings"]) == 2
    assert page["by_severity"] == {"high": 501, "critical": 1}
    assert page["assessed"] == 502 and page["measured"] == 1
    assert page["asset_count"] == 2 and page["by_verdict"]["watch"] == 1
    assert [r["id"] for r in page["findings"]] == ["item-500", "z"]


def test_filtered_summary_and_search(client):
    overview = client.get(PATH + "?asset=portal&asset=billing&limit=0").json()
    assert overview["total"] == 502 and overview["findings"] == []
    page = client.get(PATH + "?asset=billing&severity=HIGH&q=report%20500").json()
    assert page["total"] == 1 and page["findings"][0]["id"] == "item-500"
    assert client.get(PATH + "?asset=other").json()["total"] == 0
    assert client.get(PATH + "?q=%25").json()["total"] == 0
    assert client.get(PATH + "?limit=101").status_code == 422


def test_inventory_requires_read_scope_and_uses_the_credentials_tenant(
    client, monkeypatch, tmp_path
):
    from core.key_manager import KeyManager

    monkeypatch.setenv("FIXOPS_DATA_DIR", str(tmp_path))
    keys = KeyManager()
    for scope, code in (("read:sbom", 403), ("read:findings", 200)):
        _, key = keys.create_key(
            "reader", "portfolio", role="viewer", org_id="beta", scopes=[scope]
        )
        response = client.get(PATH, headers={"X-API-Key": key})
        assert response.status_code == code
        if code == 200:
            assert response.json()["total"] == 1
            assert response.json()["findings"][0]["id"] == "other"
