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
    assert reviewer.get(BASE + "/handoff").status_code == 503


def test_handoff_is_conservative_scoped_and_aggregate_only(local):
    engine, principal = local
    # Short IDs such as "01" also occur in timestamps and hashes.
    with closing(engine._conn()) as db, db:
        db.execute("UPDATE security_findings SET id='private-record-' || id")
    author, reviewer = principal("author"), principal("reviewer")
    reader = principal("reader", "viewer")
    path = BASE + "/handoff"
    no_policy = {
        "schema": "aldeci.handoff.v1",
        "scope": "tenant_open_findings",
        "status": "not_evaluated",
        "reason": "no_approved_policy",
    }
    assert reader.get(path).json() == no_policy
    decision = submit(author)
    assert reader.get(path).json() == no_policy
    assert reviewer.post(BASE + "/review", json=decision).status_code == 200

    def assert_aggregate_only(payload, *, has_change):
        assert "private-record-" not in str(payload)
        expected = set(no_policy) | {
            "policy",
            "current",
            "approved_snapshot",
            "inputs_changed",
            "approval_baseline",
        }
        if has_change:
            expected.add("change")
        assert set(payload) == expected
        assert payload["schema"] == no_policy["schema"]
        assert payload["scope"] == no_policy["scope"]
        assert type(payload["inputs_changed"]) is bool
        timestamp = "2026-10-31T09:00:00+00:00"
        assert payload["policy"] == {
            "version": decision["version"],
            "proposal_digest": decision["digest"],
            "reviewed_at": timestamp,
            "required_fields": sorted(RULE["fields"]),
            "max_age_days": RULE["max_age_days"],
        }
        for digest in (payload["approved_snapshot"], payload["current"]["snapshot"]):
            assert isinstance(digest, str) and len(digest) == 64
            assert set(digest) <= set("0123456789abcdef")
        metrics = {"as_of", "total", "complete", "gaps", "counts"}
        assert set(payload["current"]) == metrics | {"snapshot"}
        assert set(payload["approval_baseline"]) == metrics
        for section in ("current", "approval_baseline"):
            assert payload[section]["as_of"] == timestamp
            assert type(payload[section]["complete"]) is int
        if has_change:
            assert set(payload["change"]) == {"total", "gaps", "counts"}
        for section in ("current", "approval_baseline", "change"):
            if section not in payload:
                continue
            values = payload[section]
            assert type(values["total"]) is int and type(values["gaps"]) is int
            assert set(values["counts"]) == {*RULE["fields"], "stale", "invalid_date"}
            assert all(type(n) is int for n in values["counts"].values())

    res = reader.get(path)
    assert "no-store" in res.headers["cache-control"]
    gate = res.json()
    assert_aggregate_only(gate, has_change=True)
    assert gate == reader.get(BASE).json()["handoff"]
    assert gate["status"] == "blocked" and gate["reason"] == "metadata_gaps"
    assert gate["current"]["gaps"] == 4 and gate["current"]["total"] == 5
    assert gate["change"]["gaps"] == 0 and not gate["inputs_changed"]
    assert gate["policy"]["proposal_digest"] == decision["digest"]
    for private in (
        "reader",
        "reviewer",
        "author",
        "examples",
        "Not part",
        "Reviewed ownership",
        RULE["name"],
    ):
        assert private not in res.text
    assert principal("other", org="b").get(path).json() == no_policy
    with closing(engine._conn()) as db, db:
        db.execute(
            """UPDATE security_findings SET assigned_to='owner',source_tool='import',
                    asset_id='app',last_seen='2026-10-31T08:00:00Z' WHERE org_id='a'"""
        )
    clear = reader.get(path).json()
    assert_aggregate_only(clear, has_change=True)
    assert clear["status"] == "ready" and clear["reason"] == "all_records_complete"
    assert clear["change"]["gaps"] == -4 and clear["inputs_changed"]
    assert clear["change"]["counts"]["invalid_date"] == -3
    assert clear["approval_baseline"] == gate["approval_baseline"]
    with closing(engine._conn()) as db, db:
        db.execute("UPDATE security_findings SET status='resolved' WHERE org_id='a'")
    empty = reader.get(path).json()
    assert_aggregate_only(empty, has_change=False)
    assert empty["status"] == "not_evaluated" and empty["reason"] == "no_open_records"
    assert "change" not in empty


def test_handoff_requires_inventory_read_and_independent_approval(local):
    from apps.api.metadata_quality import _handoff

    _, principal = local
    denied = principal("no-inventory", "viewer", scopes=["read:sbom"])
    assert denied.get(BASE + "/handoff").status_code == 403
    author, reviewer = principal("author"), principal("reviewer")
    reviewer.post(BASE + "/review", json=submit(author)).raise_for_status()
    desk = author.get(BASE).json()
    for invalid in ({"baseline": None}, {"reviewer": "author"}, {"reviewer": None}):
        gate = _handoff({**desk["active"], **invalid}, desk["report"])
        assert (
            gate["status"] == "not_evaluated"
            and gate["reason"] == "approval_evidence_missing"
        )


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


def test_reader_can_page_matching_ids_without_expanding_reports(local):
    engine, principal = local
    reader = principal("reader", "viewer")
    with closing(engine._conn()) as db, db:
        db.executemany(
            """INSERT INTO security_findings
            (id,org_id,status,assigned_to,source_tool,asset_id,last_seen)
            VALUES (?,'a','open','','import','app','2026-10-31T08:00:00Z')""",
            [(f"r-{i:03}",) for i in range(50)],
        )
    report = preview(reader)
    assert report["gaps"] == 54 and len(report["examples"]) == 10
    body = {"rule": RULE, "snapshot": report["snapshot"], "check": "assigned_to"}
    ids = []
    for number, size in [(1, 25), (2, 25), (3, 1)]:
        result = reader.post(BASE + "/records", json={**body, "page": number})
        assert result.status_code == 200
        page = result.json()
        assert page["total"] == 51 and page["page_size"] == 25
        assert page["page"] == number and page["snapshot"] == report["snapshot"]
        assert page["check"] == "assigned_to" and len(page["records"]) == size
        for record in page["records"]:
            assert set(record) == {"id", "missing"}
            assert "assigned_to" in record["missing"]
            ids.append(record["id"])
    assert ids == ["02"] + [f"r-{i:03}" for i in range(50)]
    all_rows = reader.post(
        BASE + "/records", json=dict(body, page=1, check="all")
    ).json()
    assert all_rows["total"] == 54
    assert all_rows["records"][:10] == report["examples"]
    assert reader.get(BASE).json()["events"] == 0
    assert preview(reader) == report


def test_record_pages_recheck_snapshot_access_filter_and_bounds(local):
    engine, principal = local
    reader = principal("reader", "viewer")
    rule = {**RULE, "fields": ["assigned_to"]}
    report = preview(reader, rule)
    body = {"rule": rule, "snapshot": report["snapshot"], "page": 1}
    path = BASE + "/records"
    for change in [
        {"page": 0},
        {"page": 2},
        {"page": True},
        {"page_size": 500},
        {"check": "asset_id"},
        {"check": "title"},
        {"org_id": "b"},
    ]:
        assert reader.post(path, json={**body, **change}).status_code == 422
    denied = principal("limited", "security_analyst", scopes=["metadata:review"])
    assert denied.post(path, json=body).status_code == 403
    other = principal("different", "viewer", org="b")
    assert other.post(path, json=body).status_code == 409
    empty = other.post(path, json=dict(body, snapshot=preview(other, rule)["snapshot"]))
    assert empty.json()["records"] == [] and empty.json()["total"] == 0
    with closing(engine._conn()) as db, db:
        db.execute("UPDATE security_findings SET assigned_to='ops' WHERE id='02'")
    stale = reader.post(path, json=body)
    assert stale.status_code == 409 and "records" not in stale.json()


def test_snapshot_encoding_compatible_with_existing_approvals():
    import hashlib
    import sqlite3

    from apps.api import metadata_quality as quality

    rule = quality.Rule(**RULE)
    sample = [
        "id-α",
        "2099-01-01T09:00:00Z",
        ['asset "1"', None, "src"],
        ["assigned_to", "invalid_date"],
    ]
    previous = hashlib.sha256(quality._canonical(["a", rule.model_dump()]).encode())
    previous.update(quality._canonical(sample).encode())
    with closing(sqlite3.connect(":memory:")) as db:
        db.row_factory = sqlite3.Row
        db.execute(
            "CREATE TABLE security_findings (id, org_id, status, asset_id, assigned_to, source_tool, last_seen)"
        )
        db.execute(
            "INSERT INTO security_findings VALUES (?, 'a', 'open', ?, ?, ?, ?)",
            [sample[0], *sample[2], sample[1]],
        )
        assert quality._report(db, "a", rule)["snapshot"] == previous.hexdigest()
