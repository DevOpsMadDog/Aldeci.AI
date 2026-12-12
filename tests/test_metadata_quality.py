"""Local policy workflow over actual FastAPI authentication and SQLite."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BASE = "/api/v1/findings/console/metadata"
RULE = {
    "name": "Ownership and freshness",
    "fields": ["assigned_to", "source_tool", "asset_id"],
    "max_age_days": 30,
}


@pytest.fixture
def local(tmp_path, monkeypatch):
    from apps.api import findings_wave_b_router as wave
    from apps.api import metadata_quality as quality
    from core.key_manager import KeyManager
    from core.security_findings_engine import SecurityFindingsEngine

    monkeypatch.setenv("FIXOPS_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("FIXOPS_API_TOKEN", "isolated-operator-for-policy-test")
    engine = SecurityFindingsEngine(db_path=str(tmp_path / "inventory.db"))
    monkeypatch.setitem(wave._engines, "findings", engine)
    clock = datetime(2026, 10, 31, 9, tzinfo=timezone.utc)
    monkeypatch.setattr(quality, "_now", lambda: clock)
    with closing(engine._conn()) as db, db:
        db.executemany(
            """INSERT INTO security_findings
            (id,org_id,status,assigned_to,source_tool,asset_id,last_seen,title)
            VALUES (?,?,?,?,?,?,?, 'Not part of any quality export')""",
            [
                ("01", "a", "open", "ops", "inventory", "app1", "2026-10-01T09:00:00Z"),
                ("02", "a", "open", " ", "Unknown", "app2", "2026-09-30T09:00:00Z"),
                ("03", "a", "open", "owner", "import", "", "not a date"),
                (
                    "04",
                    "a",
                    "open",
                    "ops",
                    "import",
                    "app4",
                    "2026-10-31T09:05:01+00:00",
                ),
                ("05", "a", "open", "ops", "import", "app5", "2026-10-31T09:00:00"),
                ("06", "a", "resolved", "none", "import", "app6", ""),
                (
                    "07",
                    "b",
                    "open",
                    "finance",
                    "report",
                    "other",
                    "2026-10-31T13:00:00+04:00",
                ),
            ],
        )
    km = KeyManager()
    app = FastAPI()
    app.include_router(wave.router)

    def principal(who, role="admin", org="a", scopes=None):
        _, key = km.create_key(who, who, role=role, org_id=org, scopes=scopes)
        # Header cannot change the organisation pinned by the managed identity.
        return TestClient(app, headers={"X-API-Key": key, "X-Org-ID": "not-the-tenant"})

    return engine, principal


def preview(client, rule=RULE):
    result = client.post(BASE + "/preview", json=rule)
    assert result.status_code == 200
    return result.json()


def submit(client, rule=RULE):
    snap = preview(client, rule)["snapshot"]
    response = client.post(BASE + "/proposals", json={"rule": rule, "snapshot": snap})
    assert response.status_code == 201, response.text
    p = response.json()
    return dict(
        version=p["version"],
        digest=p["digest"],
        decision="approved",
        reason="Reviewed ownership",
    )


def test_preview_is_read_only_scoped_and_repeatable(local):
    engine, principal = local
    reader = principal("reporter", "viewer")
    assert reader.get(BASE).json()["report"] is None
    report = preview(reader)
    assert report == preview(reader)
    assert (report["total"], report["complete"], report["gaps"]) == (5, 1, 4)
    assert report["counts"] == dict(
        assigned_to=1, source_tool=1, asset_id=1, stale=1, invalid_date=3
    )
    assert [r["id"] for r in report["examples"]] == ["02", "03", "04", "05"]
    assert "Not part" not in str(report) and "app2" not in str(report)
    other = preview(principal("peer", org="b"))
    assert other["total"] == other["complete"] == 1
    with closing(engine._conn()) as db:
        assert not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='metadata_policy_events'"
        ).fetchone()


def test_two_people_review_and_reopen(local):
    engine, principal = local
    author, reviewer = principal("author"), principal("reviewer")
    decision = submit(author)
    assert author.post(BASE + "/review", json=decision).status_code == 403
    assert (
        principal("other", org="b").post(BASE + "/review", json=decision).status_code
        == 404
    )
    assert (
        reviewer.post(
            BASE + "/review", json=dict(decision, digest="a" * 64)
        ).status_code
        == 404
    )
    assert reviewer.post(BASE + "/review", json=decision).status_code == 200
    assert reviewer.post(BASE + "/review", json=decision).status_code == 409
    state = principal("auditor", "viewer").get(BASE).json()
    assert state["events"] == 2 and state["pending"] == []
    assert state["active"]["reviewer"] == "reviewer"
    assert state["active"]["author"] == "author"
    assert state["report"]["snapshot"] == state["active"]["snapshot"]
    assert principal("other", org="b").get(BASE).json()["history"] == []
    with closing(engine._conn()) as db, db:
        db.execute("UPDATE metadata_policy_events SET payload='{}' WHERE sequence=1")
    assert reviewer.get(BASE).status_code == 503


def test_source_changes_invalidate_preview_and_approval(local):
    engine, principal = local
    author, reviewer = principal("author"), principal("reviewer")
    snap = preview(author)["snapshot"]
    decision = submit(author)
    draft = {"rule": RULE, "snapshot": snap}
    assert author.post(BASE + "/proposals", json=draft).status_code == 409
    with closing(engine._conn()) as db, db:
        db.execute("UPDATE security_findings SET assigned_to='owner' WHERE id='02'")
    assert reviewer.post(BASE + "/review", json=decision).status_code == 409
    assert (
        reviewer.post(
            BASE + "/review", json=dict(decision, decision="rejected")
        ).status_code
        == 200
    )
    assert author.post(BASE + "/proposals", json=draft).status_code == 409
    assert author.get(BASE).json()["active"] is None
    assert submit(author)["version"] == 2


def test_approval_baseline_is_immutable_and_does_not_store_examples(local):
    engine, principal = local
    author, reviewer = principal("author"), principal("reviewer")
    decision = submit(author)
    approved = reviewer.post(BASE + "/review", json=decision).json()
    baseline = approved["baseline"]
    assert set(baseline) == {"as_of", "total", "complete", "gaps", "counts"}
    assert baseline["counts"]["assigned_to"] == 1
    assert baseline["total"] == 5 and baseline["gaps"] == 4
    with closing(engine._conn()) as db, db:
        db.execute("UPDATE security_findings SET status='resolved' WHERE id='02'")
    state = author.get(BASE).json()
    assert state["active"]["baseline"] == state["history"][0]["baseline"] == baseline
    assert state["report"]["total"] == 4 and state["report"]["gaps"] == 3
    assert state["report"]["snapshot"] != state["active"]["snapshot"]
    next_decision = submit(author, dict(RULE, max_age_days=45))
    declined = reviewer.post(
        BASE + "/review", json=dict(next_decision, decision="rejected")
    ).json()
    assert declined["baseline"] is None
    assert author.get(BASE).json()["active"]["baseline"] == baseline


def test_concurrent_reviews_are_serialised(local):
    _, principal = local
    author, first, second = principal("author"), principal("first"), principal("second")
    decision = submit(author)
    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(
            workers.map(
                lambda c: c.post(BASE + "/review", json=decision).status_code,
                [first, second],
            )
        )
    assert sorted(results) == [200, 409]
    assert author.get(BASE).json()["events"] == 2


def test_empty_inventory_and_write_access(local):
    _, principal = local
    empty = principal("empty", org="new")
    snap = preview(empty)
    assert snap["total"] == 0
    assert (
        empty.post(
            BASE + "/proposals", json={"rule": RULE, "snapshot": snap["snapshot"]}
        ).status_code
        == 409
    )
    author = principal(
        "author", "security_analyst", scopes=["read:findings", "write:findings"]
    )
    decision = submit(author)
    for c in [
        principal("reader", "viewer"),
        principal("limited", scopes=["read:findings"]),
    ]:
        assert c.post(BASE + "/review", json=decision).status_code == 403
        assert (
            c.post(
                BASE + "/proposals",
                json={"rule": RULE, "snapshot": preview(c)["snapshot"]},
            ).status_code
            == 403
        )
    assert author.post(BASE + "/review", json=decision).status_code == 403
    assert author.get(BASE).json()["events"] == 1


def test_later_version_cannot_be_superseded_by_old_review(local):
    _, principal = local
    author, reviewer = principal("author"), principal("reviewer")
    first = submit(author)
    second = submit(author, dict(RULE, max_age_days=45))
    assert reviewer.post(BASE + "/review", json=second).status_code == 200
    assert reviewer.post(BASE + "/review", json=first).status_code == 409
    assert reviewer.get(BASE).json()["active"]["version"] == 2


def test_metadata_only_assignments_are_separate_and_tenant_bound(local):
    _, principal = local
    propose_only = ["read:findings", "metadata:propose"]
    review_only = ["read:findings", "metadata:review"]
    author = principal("writer", "security_analyst", scopes=propose_only)
    reviewer = principal("approver", "security_analyst", scopes=review_only)
    state = reviewer.get(BASE).json()
    assert state["can_review"] and not state["can_propose"]
    decision = submit(author)
    draft = {"rule": RULE, "snapshot": preview(reviewer)["snapshot"]}
    assert reviewer.post(BASE + "/proposals", json=draft).status_code == 403
    for who, role, scopes in [
        ("second-writer", "security_analyst", propose_only),
        ("writer", "security_analyst", review_only),
        ("limited", "viewer", review_only),
        ("no-read", "security_analyst", ["metadata:review"]),
    ]:
        client = principal(who, role, scopes=scopes)
        assert client.post(BASE + "/review", json=decision).status_code == 403
    assert reviewer.post(BASE + "/review", json=decision).status_code == 200


def test_input_contract_and_example_cap(local):
    engine, principal = local
    client = principal("author")
    for patch in (
        {"fields": []},
        {"fields": ["asset_id", "asset_id"]},
        {"max_age_days": 0},
        {"fields": ["title"]},
        {"extra": True},
        {"max_age_days": True},
        {"name": "<tag>"},
    ):
        assert client.post(BASE + "/preview", json={**RULE, **patch}).status_code == 422
    with closing(engine._conn()) as db, db:
        db.executemany(
            "INSERT INTO security_findings(id,org_id,status) VALUES (?,'a','open')",
            [(f"record-{i}",) for i in range(501)],
        )
    result = preview(client)
    assert result["total"] == 506 and len(result["examples"]) == 10
