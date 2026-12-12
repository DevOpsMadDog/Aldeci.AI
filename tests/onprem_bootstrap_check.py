"""Exercise the public API on disposable first-login and restored volumes only."""

import json
import os
import sys
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

ORIGIN = "http://127.0.0.1:8000"
OPENER = build_opener(ProxyHandler({}))
DESK = "/api/v1/findings/console/metadata"
LINEAGE = "/api/v1/findings/console/lineage"
ASSETS = "/api/v1/findings/console/assets"
RECORDS = "/api/v1/security-findings/findings"


def request(auth, path, payload=None, method=None):
    body = None if payload is None else json.dumps(payload).encode()
    req = Request(
        ORIGIN + path,
        data=body,
        method=method,
        headers={**auth, "Content-Type": "application/json", "Origin": ORIGIN},
    )
    with OPENER.open(req, timeout=15) as response:
        return json.load(response)


def prepare_handoff(admin):
    """Exercise a new tenant without touching its database or using a demo feed."""
    assert request(admin, DESK + "/handoff")["reason"] == "no_approved_policy"

    def provision(name, *scopes):
        identity = request(
            admin,
            "/api/v1/auth/keys",
            {
                "user_id": name,
                "name": name,
                "role": "security_analyst" if scopes else "viewer",
                "scopes": ["read:findings", *scopes],
                "ttl_days": 1,
            },
        )
        assert identity["org_id"] == "default"
        return {"X-API-Key": identity["plaintext_key"]}

    writer = provision("qa-owner", "write:findings")
    author = provision("qa-proposer", "metadata:propose")
    reviewer = provision("qa-reviewer", "metadata:review")
    reader = provision("qa-reader")
    entry = request(
        writer,
        RECORDS,
        {
            "title": "Local operations handoff",
            "org_id": "default",
            "asset_id": "qa-queue",
            "source_tool": "custom",
            "finding_type": "compliance-gap",
            "severity": "informational",
        },
    )
    assert entry["status"] == "open" and not entry["assigned_to"]
    rule = {
        "name": "Handoff readiness",
        "max_age_days": 30,
        "fields": ["assigned_to", "asset_id", "source_tool"],
    }
    preview = request(author, DESK + "/preview", rule)
    assert preview["total"] == preview["gaps"] == 1
    proposal = request(
        author, DESK + "/proposals", {"rule": rule, "snapshot": preview["snapshot"]}
    )
    review = request(reviewer, DESK + "/preview", rule)
    assert review["snapshot"] == proposal["snapshot"]
    request(
        reviewer,
        DESK + "/review",
        {
            "version": proposal["version"],
            "digest": proposal["digest"],
            "decision": "approved",
            "reason": "Checked the local handoff policy",
        },
    )
    before = request(reader, DESK + "/handoff")
    assert before["status"] == "blocked" and before["current"]["gaps"] == 1
    missing = request(reader, LINEAGE + "?unassigned=true&q=qa-queue")
    assert missing["total"] == missing["groups"] == missing["unassigned"] == 1
    assert missing["rows"][0]["owner"] is None
    assert missing["rows"][0]["source"] == "custom"
    updated = request(
        writer,
        RECORDS + "/" + entry["id"] + "/status",
        {"status": "open", "assigned_to": "operations"},
        method="PATCH",
    )
    assert updated["last_seen"] == entry["last_seen"]
    assert updated["status"] == "open" and updated["assigned_to"] == "operations"
    after = request(reader, DESK + "/handoff")
    assert after["status"] == "ready"
    assert after["approved_snapshot"] == before["approved_snapshot"]
    assert after["policy"]["proposal_digest"] == proposal["digest"]
    assert request(reader, LINEAGE + "?unassigned=true")["total"] == 0
    print("Fresh inventory, independent approval and blocked-to-ready handoff verified")


def verify_history(admin, gate):
    """The review captured a missing owner, not the later correction."""
    history = request(admin, DESK + "/history?limit=20")
    assert history["total_approvals"] == 1
    (approval,) = history["approvals"]
    assert approval["version"] == gate["policy"]["version"]
    assert approval["reviewed_at"] == gate["policy"]["reviewed_at"]
    baseline = approval["baseline"]
    assert baseline == gate["approval_baseline"]
    assert baseline["total"] == baseline["gaps"] == 1 and baseline["complete"] == 0
    assert baseline["counts"] == {
        "assigned_to": 1,
        "asset_id": 0,
        "source_tool": 0,
        "stale": 0,
        "invalid_date": 0,
    }
    current = history["current"]
    assert current["version"] == approval["version"]
    # Separate live reads have different evaluation timestamps.
    for field in ("total", "complete", "gaps", "counts"):
        assert current["report"][field] == gate["current"][field]
    comparison = current["comparison"]
    assert comparison["from_version"] == approval["version"]
    assert comparison["reason"] == "comparable"
    assert comparison["change"]["counts"]["assigned_to"] == -1
    assert comparison["change"]["complete"] == 1


def verify_assets(admin):
    assets = request(admin, ASSETS)
    assert assets["total"] == assets["assets"] == assets["records"] == 1
    assert assets["unlinked_records"] == assets["unassigned"] == 0
    (asset,) = assets["rows"]
    assert asset["asset"] == "qa-queue" and asset["records"] == 1
    assert asset["unassigned"] == asset["missing_source_records"] == 0
    assert asset["owners"] == [{"owner": "operations", "records": 1}]
    assert asset["sources"] == [{"source": "custom", "records": 1}]


def verify_handoff(admin):
    desk = request(admin, DESK)
    assert desk["events"] == 2 and not desk["pending"]
    assert desk["active"]["author"] == "qa-proposer"
    assert desk["active"]["reviewer"] == "qa-reviewer"
    gate = desk["handoff"]
    assert gate["status"] == "ready" and gate["inputs_changed"]
    assert gate["policy"]["version"] == 1
    assert gate["policy"]["proposal_digest"] == desk["active"]["digest"]
    assert gate["approval_baseline"]["gaps"] == 1
    assert gate["current"]["total"] == gate["current"]["complete"] == 1
    assert gate["change"]["gaps"] == -1
    verify_history(admin, gate)
    verify_assets(admin)
    evidence = request(admin, LINEAGE)
    assert evidence["groups"] == evidence["total"] == evidence["owners"] == 1
    assert evidence["unassigned"] == 0
    (row,) = evidence["rows"]
    assert row["source"] == "custom" and row["asset"] == "qa-queue"
    assert row["owner"] == "operations" and row["records"] == 1
    print("Verified evidence map: one owned group")
    print("Verified policy ledger head:", desk["ledger_head"])
    print("Verified approved proposal:", gate["policy"]["proposal_digest"])
    print("Verified inventory snapshot:", gate["current"]["snapshot"])


def login(expected, password, replacement=None):
    body = {"email": "admin", "password": password}
    if replacement:
        body["new_password"] = replacement
    request = Request(
        ORIGIN + "/api/v1/auth/login",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Origin": ORIGIN},
    )
    try:
        result = OPENER.open(request, timeout=15)
    except HTTPError as exc:
        result = exc
    with result:
        assert result.status == expected, (expected, result.status)
        data = json.load(result)
        if expected != 200:
            assert "access_token" not in data and "refresh_token" not in data
            return
        assert data["user"]["email"] == data["user"]["role"] == "admin"
        auth = {"Authorization": "Bearer " + data["access_token"]}
        with OPENER.open(
            Request(ORIGIN + "/api/v1/auth/me", headers=auth), timeout=15
        ) as me:
            assert json.load(me)["id"] == data["user"]["id"]
        return auth


if __name__ == "__main__":
    new = os.environ["ALDECI_DISPOSABLE_QA_PASSWORD"]
    if sys.argv[1] == "setup":
        login(428, "admin")
        login(200, "admin", new)
    else:
        assert sys.argv[1] == "restored"
    login(401, "admin")
    session = login(200, new)
    if sys.argv[1] == "setup":
        prepare_handoff(session)
    verify_handoff(session)
    print("Local identity, password replacement and handoff API verified:", sys.argv[1])
