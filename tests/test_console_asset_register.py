"""Read-only console asset register against a temporary SQLite inventory."""

from contextlib import closing
from datetime import datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

PATH = "/api/v1/findings/console/assets"


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("FIXOPS_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("FIXOPS_API_TOKEN", "local-asset-register-test")
    from apps.api import findings_wave_b_router as wave
    from core.security_findings_engine import SecurityFindingsEngine

    engine = SecurityFindingsEngine(
        db_path=str(tmp_path / "security_findings_engine.db")
    )
    monkeypatch.setitem(wave._engines, "findings", engine)
    with closing(engine._conn()) as db, db:
        db.executemany(
            """INSERT INTO security_findings
               (id, org_id, status, asset_id, assigned_to, source_tool, last_seen)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            [
                (
                    "1",
                    "alpha",
                    "open",
                    " Ledger ",
                    " Pat ",
                    " File ",
                    "2026-01-01T02:00:00+04:00",
                ),
                ("2", "alpha", "open", "Ledger", "Pat", "File", "2025-12-31T23:00:00Z"),
                ("3", "alpha", "open", "Ledger", "Jo", "CSV", "2026-02-30T01:00:00Z"),
                ("4", "alpha", "open", "Ledger", " Unknown ", "-", ""),
                ("5", "alpha", "open", "A_B", "Pat", "File", ""),
                ("6", "alpha", "open", "A%B", "unassigned", "CSV", "bad"),
                ("7", "alpha", "open", "N/A", "Eli", "Export", ""),
                ("8", "alpha", "open", " \t", "None", "null", ""),
                ("9", "beta", "open", "Ledger", "Other", "Hidden", ""),
                ("10", "alpha", "resolved", "Ledger", "Other", "Hidden", ""),
                ("11", "alpha", "in-progress", "Elsewhere", "", "", ""),
            ],
        )
    app = FastAPI()
    app.include_router(wave.router)
    with TestClient(
        app, headers={"X-API-Key": "local-asset-register-test", "X-Org-ID": "alpha"}
    ) as http:
        yield http


def page(client, **params):
    response = client.get(PATH, params=params)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    body = response.json()
    assert datetime.fromisoformat(body.pop("as_of")).tzinfo is not None
    return body


def test_open_tenant_groups_and_missing_labels(client):
    result = page(client)
    rows = result.pop("rows")
    assert result == {
        "records": 8,
        "total": 4,
        "assets": 3,
        "owners": 3,
        "sources": 3,
        "unassigned": 3,
        "unlinked_records": 2,
        "limit": 25,
        "offset": 0,
    }
    assert [row["asset"] for row in rows] == ["Ledger", None, "A%B", "A_B"]
    assert rows[0] == {
        "asset": "Ledger",
        "records": 4,
        "unassigned": 1,
        "owner_count": 2,
        "source_count": 2,
        "missing_source_records": 1,
        "last_seen": "2025-12-31T23:00:00+00:00",
        "owners": [{"owner": "Pat", "records": 2}, {"owner": "Jo", "records": 1}],
        "sources": [
            {"source": "File", "records": 2},
            {"source": None, "records": 1},
            {"source": "CSV", "records": 1},
        ],
    }
    assert rows[1]["owners"] == [{"owner": "Eli", "records": 1}]
    assert rows[1]["missing_source_records"] == rows[1]["unassigned"] == 1
    assert rows[2]["last_seen"] is None
    assert rows[2]["owners"] == []


def test_asset_only_literal_search_and_whole_group_filter(client):
    assert page(client, q="_")["rows"][0]["asset"] == "A_B"
    assert page(client, q="%")["rows"][0]["asset"] == "A%B"
    assert page(client, q="%")["total"] == page(client, q="_")["total"] == 1
    for query in ("Pat", "File", "N/A", "Elsewhere"):
        empty = page(client, q=query)
        assert empty.pop("rows") == []
        assert not any(v for k, v in empty.items() if k != "limit")
    gaps = page(client, unassigned=True)
    assert gaps["total"] == 3 and gaps["records"] == 7
    assert gaps["unassigned"] == 3
    assert gaps["rows"] == page(client)["rows"][:3]
    ledger = page(client, q=" eDg ", unassigned=True)
    assert ledger["rows"] == gaps["rows"][:1]
    assert ledger["total"] == ledger["assets"] == ledger["unassigned"] == 1
    assert ledger["owners"] == ledger["sources"] == 2
    assert ledger["records"] == 4 and ledger["unlinked_records"] == 0


def test_page_order_and_totals_past_end(client):
    all_rows = page(client)
    for offset in (0, 1, 2, 3, 4, 2147483647):
        assert page(client, limit=1, offset=offset) == {
            **all_rows,
            "limit": 1,
            "offset": offset,
            "rows": all_rows["rows"][offset : offset + 1],
        }


def test_bounded_breakdowns_do_not_clip_totals(client):
    from apps.api import findings_wave_b_router as wave

    with closing(wave._engines["findings"]._conn()) as db, db:
        db.executemany(
            """INSERT INTO security_findings
               (id, org_id, status, asset_id, assigned_to, source_tool)
               VALUES (?, 'alpha', 'open', 'Straße', ?, ?)""",
            [
                (f"row-{i}", f"owner-{n:02}", f"tool-{n:02}")
                for i, n in enumerate([*range(12), 11])
            ],
        )
    result = page(client, q="STRASSE")
    (row,) = result["rows"]
    assert row["records"] == result["records"] == 13
    assert row["owner_count"] == result["owners"] == 12
    assert row["source_count"] == result["sources"] == 12
    assert len(row["owners"]) == len(row["sources"]) == 10
    assert row["owners"][0] == {"owner": "owner-11", "records": 2}
    assert row["sources"][0] == {"source": "tool-11", "records": 2}
    assert row["sources"][-1] == {"source": "tool-08", "records": 1}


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


def test_cold_read_never_constructs_or_backfills(client, monkeypatch, tmp_path):
    from apps.api import findings_wave_b_router as wave

    monkeypatch.delitem(wave._engines, "findings")
    assert page(client)["records"] == 8
    assert "findings" not in wave._engines
    missing = tmp_path / "absent"
    monkeypatch.setenv("FIXOPS_DATA_DIR", str(missing))
    assert client.get(PATH).status_code == 503
    assert not missing.exists()
