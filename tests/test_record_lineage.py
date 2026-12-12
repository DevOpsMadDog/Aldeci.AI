"""HTTP contract tests using only a temporary SQLite inventory."""

from contextlib import closing
from datetime import datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

PATH = "/api/v1/findings/console/lineage"


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("FIXOPS_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("FIXOPS_API_TOKEN", "local-lineage-test")
    from apps.api import findings_wave_b_router as wave
    from core.security_findings_engine import SecurityFindingsEngine

    engine = SecurityFindingsEngine(
        db_path=str(tmp_path / "security_findings_engine.db")
    )
    monkeypatch.setitem(wave._engines, "findings", engine)
    with closing(engine._conn()) as db, db:
        db.executemany(
            """INSERT INTO security_findings
               (id, org_id, status, source_tool, asset_id, assigned_to, last_seen)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            [
                (
                    "1",
                    "alpha",
                    "open",
                    " File ",
                    " Ledger ",
                    " Pat ",
                    "2026-01-01T02:00:00+04:00",
                ),
                ("2", "alpha", "open", "File", "Ledger", "Pat", "2025-12-31T23:00:00Z"),
                ("3", "alpha", "open", "File", "Ledger", "Pat", "2026-02-30T00:00:00Z"),
                ("4", "alpha", "open", "File", "Ledger", "  ", "unknown"),
                ("5", "alpha", "open", "File", "Ledger", "", ""),
                ("6", "alpha", "open", " \t", "\n", "\t", "bad"),
                ("7", "alpha", "open", "CSV%", "A_B", "Unknown", ""),
                ("8", "alpha", "open", "CSV%", "A_B", "Pat", ""),
                ("9", "alpha", "open", "CSV%", "AX B", "Pat", ""),
                ("10", "alpha", "resolved", "Other", "Ledger", "", ""),
                ("11", "alpha", "triaged", "Other", "Ledger", "", ""),
                ("12", "beta", "open", "Other", "Payroll", "Alex", ""),
            ],
        )
    app = FastAPI()
    app.include_router(wave.router)
    with TestClient(
        app, headers={"X-API-Key": "local-lineage-test", "X-Org-ID": "alpha"}
    ) as http:
        yield http


def get_page(client, **params):
    response = client.get(PATH, params=params)
    assert response.status_code == 200, response.text
    body = response.json()
    assert datetime.fromisoformat(body.pop("as_of")).tzinfo is not None
    return body


def test_counts_group_labels_and_latest_valid_instant(client):
    page = get_page(client)
    rows = page.pop("rows")
    assert page == {
        "total": 9,
        "groups": 6,
        "unassigned": 4,
        "sources": 2,
        "assets": 3,
        "owners": 1,
        "limit": 25,
        "offset": 0,
    }
    assert len(rows) == 6
    assert rows[0] == {
        "source": "File",
        "asset": "Ledger",
        "owner": "Pat",
        "records": 3,
        "last_seen": "2025-12-31T23:00:00+00:00",
    }
    assert rows[1] == dict(
        source="File", asset="Ledger", owner=None, records=2, last_seen=None
    )
    assert rows[2] == dict(
        source=None, asset=None, owner=None, records=1, last_seen=None
    )
    assert [(r["asset"], r["owner"]) for r in rows[3:]] == [
        ("AX B", "Pat"),
        ("A_B", None),
        ("A_B", "Pat"),
    ]


def test_literal_search_and_unassigned_filter_before_counts(client):
    assert get_page(client, q="%")["total"] == 3
    assert get_page(client, q="_")["total"] == 2
    assert get_page(client, q="  pAT ")["total"] == 5
    assert get_page(client, q="fiLE")["total"] == 5
    assert get_page(client, unassigned=True)["total"] == 4
    assert get_page(client, q="EDG", unassigned=True) == {
        "total": 2,
        "groups": 1,
        "unassigned": 2,
        "sources": 1,
        "assets": 1,
        "owners": 0,
        "limit": 25,
        "offset": 0,
        "rows": [
            dict(source="File", asset="Ledger", owner=None, records=2, last_seen=None)
        ],
    }
    empty = get_page(client, q="Other")
    assert empty["rows"] == []
    for name in ("total", "groups", "unassigned", "sources", "assets", "owners"):
        assert empty[name] == 0


def test_placeholder_labels_are_not_distinct_tools_assets_or_assignees(client):
    from apps.api import findings_wave_b_router as wave

    labels = [" N/A ", "nOnE", "-", " null", " UNKNOWN ", "Unassigned"]
    engine = wave._engines["findings"]
    with closing(engine._conn()) as db, db:
        db.executemany(
            """INSERT INTO security_findings
               (id, org_id, status, source_tool, asset_id, assigned_to, last_seen)
               VALUES (?, 'alpha', 'open', ?, ?, ?, '')""",
            [(f"bad-{i}", word, word, word) for i, word in enumerate(labels)],
        )
    missing = get_page(client, unassigned=True)
    assert missing["total"] == 4 + len(labels)
    assert missing["rows"][0] == dict(
        source=None, asset=None, owner=None, records=1 + len(labels), last_seen=None
    )
    assert missing["owners"] == 0 and missing["groups"] == 3
    assert get_page(client, q="Unknown")["total"] == 0


def test_stable_pages_include_totals_past_end(client):
    expected = get_page(client)
    for offset in (0, 2, 4, 6, 2147483647):
        assert get_page(client, offset=offset, limit=2) == {
            **expected,
            "limit": 2,
            "offset": offset,
            "rows": expected["rows"][offset : offset + 2],
        }


@pytest.mark.parametrize(
    "params",
    [
        {"limit": 0},
        {"limit": 101},
        {"offset": -1},
        {"offset": 2147483648},
        {"q": "x" * 121},
        {"unassigned": "invalid"},
    ],
)
def test_invalid_filters(client, params):
    assert client.get(PATH, params=params).status_code == 422


def test_read_scope_and_credential_bound_tenant(client):
    from core.key_manager import KeyManager

    keys = KeyManager()
    for scope, code in (("read:sbom", 403), ("read:findings", 200)):
        _, key = keys.create_key(
            "reader", "lineage", role="viewer", org_id="beta", scopes=[scope]
        )
        response = client.get(PATH, headers={"X-API-Key": key})
        assert response.status_code == code
        if code == 200:
            assert response.json()["total"] == 1
            assert response.json()["rows"][0]["asset"] == "Payroll"


def test_cold_read_does_not_initialize_or_backfill(client, monkeypatch, tmp_path):
    from apps.api import findings_wave_b_router as wave

    monkeypatch.delitem(wave._engines, "findings")
    assert get_page(client)["total"] == 9
    assert "findings" not in wave._engines
    missing = tmp_path / "not-created"
    monkeypatch.setenv("FIXOPS_DATA_DIR", str(missing))
    assert client.get(PATH).status_code == 503
    assert not missing.exists()
