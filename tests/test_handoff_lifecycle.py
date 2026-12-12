"""Handoff transitions over the same temporary FastAPI and SQLite inventory."""

from contextlib import closing
from datetime import datetime, timedelta

from tests import test_metadata_quality
from tests.test_metadata_quality import BASE, RULE, submit

local = test_metadata_quality.local


def handoff(reader):
    response = reader.get(BASE + "/handoff")
    response.raise_for_status()
    gate = response.json()
    assert reader.get(BASE).json()["handoff"] == gate
    return gate


def test_clock_alone_can_invalidate_a_draft_then_block_the_active_rule(
    local, monkeypatch
):
    from apps.api import metadata_quality

    _, principal = local
    author, reviewer = principal("writer", org="b"), principal("checker", org="b")
    reviewer.post(BASE + "/review", json=submit(author)).raise_for_status()
    ready = handoff(author)
    assert ready["status"] == "ready" and not ready["inputs_changed"]
    draft = submit(author, dict(RULE, max_age_days=1))

    # The record's +04:00 timestamp is the same instant as the UTC approval.
    start = datetime.fromisoformat(ready["current"]["as_of"])
    now = start + timedelta(days=1, seconds=1)
    monkeypatch.setattr(metadata_quality, "_now", lambda: now)
    assert reviewer.post(BASE + "/review", json=draft).status_code == 409
    state = reviewer.get(BASE).json()
    assert state["events"] == 3 and state["pending"][0]["version"] == draft["version"]
    assert state["handoff"]["policy"] == ready["policy"]

    now = start + timedelta(days=30)
    boundary = handoff(author)
    assert boundary["status"] == "ready" and not boundary["inputs_changed"]
    now += timedelta(seconds=1)
    aged = handoff(author)
    assert aged["status"] == "blocked" and aged["inputs_changed"]
    assert aged["change"]["counts"]["stale"] == aged["change"]["gaps"] == 1
    assert aged["approval_baseline"] == ready["approval_baseline"]
    assert aged["approved_snapshot"] == ready["current"]["snapshot"]


def test_only_an_independently_approved_replacement_resets_the_baseline(local):
    engine, principal = local
    author, reviewer = principal("writer", org="b"), principal("checker", org="b")
    reviewer.post(BASE + "/review", json=submit(author)).raise_for_status()
    with closing(engine._conn()) as db, db:
        db.execute("UPDATE security_findings SET assigned_to=' N/A ' WHERE org_id='b'")
    blocked = handoff(author)
    assert blocked["status"] == "blocked" and blocked["change"]["gaps"] == 1
    narrower = dict(RULE, fields=["asset_id"])
    draft = submit(author, narrower)
    assert author.post(BASE + "/review", json=draft).status_code == 403
    assert handoff(reviewer) == blocked
    reviewer.post(
        BASE + "/review", json=dict(draft, decision="rejected")
    ).raise_for_status()
    assert handoff(author) == blocked

    replacement = submit(author, narrower)
    reviewer.post(BASE + "/review", json=replacement).raise_for_status()
    ready = handoff(author)
    assert ready["status"] == "ready" and ready["policy"]["version"] == 3
    assert ready["policy"]["proposal_digest"] == replacement["digest"]
    assert not ready["inputs_changed"] and ready["change"]["gaps"] == 0
    assert ready["approval_baseline"]["counts"] == {
        "asset_id": 0,
        "stale": 0,
        "invalid_date": 0,
    }


def test_tenant_inventory_loss_and_replacement_are_measured_against_approval(local):
    engine, principal = local
    author, reviewer = principal("writer", org="b"), principal("checker", org="b")
    reviewer.post(BASE + "/review", json=submit(author)).raise_for_status()
    original = handoff(author)
    with closing(engine._conn()) as db, db:
        db.execute("UPDATE security_findings SET status='resolved' WHERE org_id='a'")
    assert handoff(author) == original

    draft = submit(author, dict(RULE, max_age_days=7))
    with closing(engine._conn()) as db, db:
        db.execute("UPDATE security_findings SET status='resolved' WHERE org_id='b'")
    assert reviewer.post(BASE + "/review", json=draft).status_code == 409
    empty = handoff(author)
    assert empty["status"] == "not_evaluated" and empty["reason"] == "no_open_records"
    assert empty["current"]["total"] == 0 and empty["inputs_changed"]
    assert empty["policy"] == original["policy"]

    with closing(engine._conn()) as db, db:
        db.execute(
            """INSERT INTO security_findings
               (id,org_id,status,assigned_to,source_tool,asset_id,last_seen)
               VALUES ('08','b','open','finance','report','other','2026-10-31T13:00:00+04:00')"""
        )
    replaced = handoff(author)
    assert replaced["status"] == "ready" and replaced["inputs_changed"]
    assert replaced["change"] == original["change"]
    with closing(engine._conn()) as db, db:
        db.execute(
            "UPDATE security_findings SET status='open', asset_id='' WHERE id='07'"
        )
    expanded = handoff(author)
    assert expanded["status"] == "blocked" and expanded["current"]["total"] == 2
    assert expanded["change"]["total"] == expanded["change"]["gaps"] == 1
    assert expanded["change"]["counts"]["asset_id"] == 1
    assert expanded["approval_baseline"] == original["approval_baseline"]
