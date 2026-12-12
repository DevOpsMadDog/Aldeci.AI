"""Read approval history through the real metadata workflow on disposable SQLite."""

from contextlib import closing
from datetime import timedelta
from pathlib import Path

import pytest

from tests import test_metadata_quality
from tests.test_metadata_quality import BASE, RULE, submit

local = test_metadata_quality.local
HISTORY = BASE + "/history"


def history(reader, **params):
    response = reader.get(HISTORY, params=params)
    assert response.status_code == 200, response.text
    assert {"private", "no-store"} <= {
        item.strip() for item in response.headers["cache-control"].split(",")
    }
    return response.json()


def approve(author, reviewer, rule=RULE):
    result = reviewer.post(BASE + "/review", json=submit(author, rule))
    assert result.status_code == 200, result.text
    return result.json()


def test_empty_history_excludes_drafts_and_declined_reviews(local):
    engine, principal = local
    reader = principal("observer", "viewer")
    author, reviewer = principal("author"), principal("reviewer")
    empty = {
        "schema": "aldeci.metadata.history.v1",
        "scope": "tenant_open_findings",
        "total_approvals": 0,
        "approvals": [],
        "current": None,
    }
    assert history(reader) == empty
    with closing(engine._conn()) as db:
        assert not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='metadata_policy_events'"
        ).fetchone()
    draft = submit(author)
    assert author.post(BASE + "/review", json=draft).status_code == 403
    assert history(reader) == empty
    rejected = dict(draft, decision="rejected")
    reviewer.post(BASE + "/review", json=rejected).raise_for_status()
    assert history(reader) == empty
    assert reader.get(BASE).json()["events"] == 2


def test_only_the_readers_tenant_appears_in_aggregate_history(local):
    _, principal = local
    first = approve(principal("first-writer"), principal("first-checker"))
    other = approve(
        principal("peer-writer", org="b"),
        principal("peer-checker", org="b"),
        dict(RULE, name="Other policy"),
    )
    reader = principal("observer", "viewer")
    result = history(reader, org_id="b")
    assert result["total_approvals"] == 1
    assert result["approvals"] == [
        {
            "version": first["version"],
            "reviewed_at": first["reviewed_at"],
            "rule": first["rule"],
            "baseline": first["baseline"],
            "comparison": None,
        }
    ]
    assert result["current"]["report"] == first["baseline"]
    assert result["current"]["report"]["total"] == 5
    peer = history(principal("peer", "viewer", org="b"))
    assert peer["approvals"][0]["baseline"] == other["baseline"]
    assert peer["current"]["report"]["total"] == 1
    for private in (
        "first-writer",
        "first-checker",
        "Reviewed ownership",
        "Other policy",
        "examples",
        "snapshot",
        "Not part",
        "app2",
    ):
        assert private not in str(result)
    limited = principal("limited", "security_analyst", scopes=["metadata:review"])
    assert limited.get(HISTORY).status_code == 403


def test_comparisons_use_previous_approval_even_outside_limit(local):
    engine, principal = local
    author, reviewer = principal("writer", org="b"), principal("checker", org="b")
    reader = principal("reader", "viewer", org="b")
    first = approve(author, reviewer)
    rejected = dict(submit(author, dict(RULE, max_age_days=7)), decision="rejected")
    reviewer.post(BASE + "/review", json=rejected).raise_for_status()
    with closing(engine._conn()) as db, db:
        db.execute("UPDATE security_findings SET assigned_to='' WHERE org_id='b'")
    latest = approve(author, reviewer, dict(RULE, name="Renamed rule"))
    submit(author, dict(RULE, name="Not approved yet"))
    with closing(engine._conn()) as db, db:
        db.execute("UPDATE security_findings SET assigned_to='team' WHERE org_id='b'")
        db.execute(
            """INSERT INTO security_findings
               (id,org_id,status,assigned_to,source_tool,asset_id,last_seen)
               VALUES ('08','b','open','team','import','app','2026-10-31T09:00:00Z')"""
        )
    result = history(reader)
    assert [row["version"] for row in result["approvals"]] == [3, 1]
    assert result["approvals"][1]["baseline"] == first["baseline"]
    latest_row = result["approvals"][0]
    assert latest_row["baseline"] == latest["baseline"]
    zeros = dict.fromkeys(latest["baseline"]["counts"], 0)
    assert latest_row["comparison"] == {
        "from_version": 1,
        "reason": "comparable",
        "change": dict(total=0, complete=-1, gaps=1, counts=dict(zeros, assigned_to=1)),
    }
    current = result["current"]
    assert current["version"] == 3
    assert current["comparison"] == {
        "from_version": 3,
        "reason": "comparable",
        "change": dict(
            total=1, complete=2, gaps=-1, counts=dict(zeros, assigned_to=-1)
        ),
    }
    assert history(reader, limit=1) == dict(result, approvals=[latest_row])
    assert result["total_approvals"] == 2
    assert reader.get(BASE).json()["events"] == 7


@pytest.mark.parametrize("change", [{"fields": ["asset_id"]}, {"max_age_days": 60}])
def test_different_requirements_do_not_report_a_delta(local, change):
    _, principal = local
    author, reviewer = principal("writer"), principal("checker")
    approve(author, reviewer)
    approve(author, reviewer, {**RULE, **change})
    result = history(reviewer)
    assert result["approvals"][0]["comparison"] == {
        "from_version": 1,
        "reason": "rule_changed",
        "change": None,
    }
    assert result["current"]["comparison"]["reason"] == "comparable"
    assert result["current"]["comparison"]["change"]["gaps"] == 0


def test_baseline_is_recorded_at_review_not_recomputed_on_read(local, monkeypatch):
    from apps.api import metadata_quality

    engine, principal = local
    author, reviewer = principal("writer", org="b"), principal("checker", org="b")
    draft = submit(author, dict(RULE, max_age_days=1))
    now = metadata_quality._now() + timedelta(hours=1)
    monkeypatch.setattr(metadata_quality, "_now", lambda: now)
    reviewer.post(BASE + "/review", json=draft).raise_for_status()
    recorded = history(reviewer)["approvals"][0]
    assert recorded["reviewed_at"] == recorded["baseline"]["as_of"] == now.isoformat()
    assert recorded["baseline"]["gaps"] == 0
    now += timedelta(days=1)
    aged = history(reviewer)
    assert aged["approvals"] == [recorded]
    assert aged["current"]["report"]["as_of"] == now.isoformat()
    assert aged["current"]["comparison"]["change"]["counts"]["stale"] == 1
    with closing(engine._conn()) as db, db:
        db.execute("UPDATE security_findings SET status='resolved' WHERE org_id='b'")
    empty = history(reviewer)
    assert empty["approvals"] == [recorded]
    assert empty["current"]["report"]["total"] == 0
    assert empty["current"]["comparison"] == {
        "from_version": 1,
        "reason": "no_open_records",
        "change": None,
    }


def test_history_limits(local):
    _, principal = local
    author, reviewer = principal("writer"), principal("checker")
    for number in range(21):
        approve(author, reviewer, dict(RULE, name=f"Revision {number}"))
    page = history(reviewer)
    assert page["total_approvals"] == 21
    assert [row["version"] for row in page["approvals"]] == list(range(21, 1, -1))
    assert len(history(reviewer, limit=50)["approvals"]) == 21
    for limit in (0, 51, "bad"):
        assert reviewer.get(HISTORY, params={"limit": limit}).status_code == 422


def test_cold_read_does_not_create_missing_inventory(local, monkeypatch, tmp_path):
    from apps.api import findings_wave_b_router as wave
    from core.security_findings_engine import _default_db

    _, principal = local
    reader = principal("observer", "viewer")
    monkeypatch.delitem(wave._engines, "findings")
    missing = Path(_default_db())
    assert missing.parent == tmp_path
    assert not missing.exists()
    assert reader.get(HISTORY).status_code == 503
    assert not missing.exists()
    assert "findings" not in wave._engines


@pytest.mark.parametrize("problem", ["ledger", "missing_baseline", "storage"])
def test_unavailable_history_never_looks_like_an_empty_report(
    local, monkeypatch, tmp_path, problem
):
    from apps.api import metadata_quality

    engine, principal = local
    author, reviewer = principal("writer"), principal("checker")
    if problem == "missing_baseline":
        # Emulate a valid older review event written before baselines existed.
        append = metadata_quality._append

        def legacy_append(db, org, seq, previous, version, event, data):
            if event == "review":
                data = {key: value for key, value in data.items() if key != "baseline"}
            return append(db, org, seq, previous, version, event, data)

        monkeypatch.setattr(metadata_quality, "_append", legacy_append)
    approve(author, reviewer)
    if problem == "ledger":
        with closing(engine._conn()) as db, db:
            db.execute(
                "UPDATE metadata_policy_events SET payload='{}' WHERE sequence=1"
            )
    if problem == "storage":
        # An existing directory cannot be opened as a SQLite database.
        directory = tmp_path / "private-database-path"
        directory.mkdir()
        monkeypatch.setattr(engine, "db_path", str(directory))
    response = reviewer.get(HISTORY)
    assert response.status_code == 503
    assert "approvals" not in response.json()
    assert "private-database-path" not in response.text
