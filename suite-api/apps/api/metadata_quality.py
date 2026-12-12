"""Local record-quality policies. No executable expressions or remote calls.

Keep policy events beside the source records so BEGIN IMMEDIATE protects both
the rechecked snapshot and the review decision in a single SQLite transaction.
"""

import hashlib
import json
import logging
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from typing import Literal

from apps.api.auth_deps import api_key_auth
from apps.api.dependencies import get_org_id
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

router = APIRouter(
    prefix="/api/v1/findings/console/metadata",
    dependencies=[Depends(api_key_auth)],
    tags=["Metadata quality"],
)
log = logging.getLogger(__name__)
_TEXT = r"^[A-Za-z0-9][A-Za-z0-9 .,:_()-]*$"
_HEX = r"^[0-9a-f]{64}$"
_MISSING = {"", "unknown", "none", "unassigned", "null", "n/a", "-"}
_REVIEWERS = {"admin", "org_admin", "super_admin"}
_AUTHORS = _REVIEWERS | {"security_analyst", "analyst"}
_PAGE_SIZE = 25


class Rule(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=3, max_length=64, pattern=_TEXT)
    fields: list[Literal["assigned_to", "source_tool", "asset_id"]] = Field(
        min_length=1, max_length=3
    )
    max_age_days: int = Field(strict=True, ge=1, le=3650)

    @field_validator("fields")
    @classmethod
    def unique_fields(cls, value):
        if len(set(value)) != len(value):
            raise ValueError("Duplicate field")
        return sorted(value)

    @field_validator("name")
    @classmethod
    def plain_name(cls, value):
        if "www." in value.lower():
            raise ValueError("Links are not permitted")
        return value


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rule: Rule
    snapshot: str = Field(pattern=_HEX)


class RecordPage(Proposal):
    page: int = Field(strict=True, ge=1, le=2147483647)
    check: Literal[
        "all", "assigned_to", "source_tool", "asset_id", "stale", "invalid_date"
    ] = "all"


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    version: int = Field(strict=True, ge=1)
    digest: str = Field(pattern=_HEX)
    decision: Literal["approved", "rejected"]
    reason: str = Field(min_length=5, max_length=200, pattern=_TEXT)

    @field_validator("reason")
    @classmethod
    def plain_reason(cls, value):
        if "www." in value.lower():
            raise ValueError("Links are not permitted")
        return value


def _now():
    return datetime.now(timezone.utc)


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(value):
    return hashlib.sha256(_canonical(value).encode()).hexdigest()


def _identity(request, org):
    state = request.state
    role = getattr(state, "user_role", "")
    actor = str(getattr(state, "user_id", "") or "").strip() or None
    tenant = str(getattr(state, "org_id", "") or "").strip()
    if getattr(state, "demo_mode", False) or (actor and tenant != org):
        raise HTTPException(403, "A tenant-bound account is required.")
    scopes = set(getattr(state, "user_scopes", []) or [])
    if not scopes.intersection({"admin:all", "read:findings", "findings:read"}):
        raise HTTPException(403, "Read access to this inventory is required.")
    can_write = bool(scopes.intersection({"admin:all", "write:findings"}))
    # Explicit metadata-only assignments need not grant administrators'
    # privileges or inventory mutation rights to the people doing a review.
    author = role in _AUTHORS and (can_write or "metadata:propose" in scopes)
    reviewer = (role in _REVIEWERS and can_write) or (
        role in _AUTHORS and "metadata:review" in scopes
    )
    return {
        "actor": actor,
        "can_propose": bool(actor and author),
        "can_review": bool(actor and reviewer),
    }


def _age_issue(raw, now, cutoff):
    try:
        observed = datetime.fromisoformat((raw or "").replace("Z", "+00:00"))
        if observed.tzinfo is None or observed > now + timedelta(minutes=5):
            return "invalid_date"
        return "stale" if observed < cutoff else None
    except (ValueError, TypeError, AttributeError, OverflowError):
        return "invalid_date"


def _report(db, org, rule, *, page=None):
    # Stream a fixed projection of ordinary inventory metadata. Never read
    # source payloads or free-text issue descriptions into the report.
    now = _now()
    cutoff = now - timedelta(days=rule.max_age_days)
    counts = dict.fromkeys([*rule.fields, "stale", "invalid_date"], 0)
    examples = []
    total = gaps = 0
    offset = (page.page - 1) * _PAGE_SIZE if page else 0
    selected = page.check if page else "all"
    if selected != "all" and selected not in counts:
        raise HTTPException(422, "Select a check enabled by the report.")
    # Only arrays of fixed-order scalars are encoded in the row loop. Reuse
    # an encoder rather than constructing one per row; preserve existing hashes.
    encode = json.JSONEncoder(separators=(",", ":"), allow_nan=False).encode
    snapshot = hashlib.sha256(_canonical([org, rule.model_dump()]).encode())
    rows = db.execute(
        """SELECT id, assigned_to, source_tool, asset_id, last_seen
           FROM security_findings WHERE org_id = ? AND status = 'open' ORDER BY id""",
        (org,),
    )
    for row in rows:
        total += 1
        missing = [
            field
            for field in rule.fields
            if str(row[field] or "").strip().lower() in _MISSING
        ]
        issue = _age_issue(row["last_seen"], now, cutoff)
        if issue:
            missing.append(issue)
        # Include actual inputs and the age classification, not wall-clock
        # time. A recrossed threshold or changed field invalidates approval.
        snapshot.update(
            encode(
                [row["id"], row["last_seen"], [row[f] for f in rule.fields], missing]
            ).encode()
        )
        if missing:
            gaps += 1
            for field in missing:
                counts[field] += 1
            if page:
                if selected != "all" and selected not in missing:
                    continue
                position = gaps if selected == "all" else counts[selected]
                if position <= offset or position > offset + _PAGE_SIZE:
                    continue
            if page or len(examples) < 10:
                examples.append({"id": row["id"], "missing": missing})
    if page:
        if snapshot.hexdigest() != page.snapshot:
            raise HTTPException(
                409, "Records changed. Refresh the report or preview the rule again."
            )
        matched = gaps if selected == "all" else counts[selected]
        if offset and offset >= matched:
            raise HTTPException(422, "Page outside the selected results.")
        return {
            "snapshot": page.snapshot,
            "check": selected,
            "page": page.page,
            "page_size": _PAGE_SIZE,
            "total": matched,
            "records": examples,
        }
    return {
        "rule": rule.model_dump(),
        "as_of": now.isoformat(),
        "snapshot": snapshot.hexdigest(),
        "counts": counts,
        "total": total,
        "complete": total - gaps,
        "gaps": gaps,
        "examples": examples,
    }


@contextmanager
def _transaction(write=False):
    from apps.api.findings_wave_b_router import _findings_engine

    try:
        with closing(_findings_engine()._conn()) as db, db:
            if not write:
                db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            if write:
                db.execute(
                    """CREATE TABLE IF NOT EXISTS metadata_policy_events (
                       org_id TEXT NOT NULL, sequence INTEGER NOT NULL,
                       version INTEGER NOT NULL, event TEXT NOT NULL,
                       payload TEXT NOT NULL, digest TEXT NOT NULL,
                       PRIMARY KEY(org_id, sequence), UNIQUE(org_id, version, event)
                    )"""
                )
            yield db
    except sqlite3.Error as exc:
        log.error("Metadata store unavailable (%s)", type(exc).__name__)
        raise HTTPException(
            503, "Local metadata store unavailable. Retry later."
        ) from exc


def _ledger(db, org):
    # Reconstruct only verified, append-only events. This detects accidental
    # history changes, not a privileged rewrite or truncation of the database.
    policies = {}
    previous = "0" * 64
    seq = 0
    if db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='metadata_policy_events'"
    ).fetchone():
        for row in db.execute(
            "SELECT * FROM metadata_policy_events WHERE org_id=? ORDER BY sequence",
            (org,),
        ):
            seq += 1
            version, event = row["version"], row["event"]
            expected = _digest([org, seq, version, event, previous, row["payload"]])
            if row["sequence"] != seq or expected != row["digest"]:
                raise HTTPException(503, "Policy history could not be verified.")
            previous = expected
            payload = json.loads(row["payload"])
            if event == "propose":
                policies[version] = dict(payload, version=version, digest=expected)
            else:
                policies[version].update(payload)
    return policies, seq, previous


def _append(db, org, seq, previous, version, event, data):
    payload = _canonical(data)
    digest = _digest([org, seq + 1, version, event, previous, payload])
    db.execute(
        """INSERT INTO metadata_policy_events
        (org_id, sequence, version, event, payload, digest) VALUES (?, ?, ?, ?, ?, ?)""",
        (org, seq + 1, version, event, payload, digest),
    )
    return digest


def _active(policies):
    return next(
        (p for p in reversed(policies.values()) if p["status"] == "approved"), None
    )


def _handoff(active, report):
    """One decision for the UI and downstream tools, with no record or person IDs."""
    result = {
        "schema": "aldeci.handoff.v1",
        "scope": "tenant_open_findings",
        "status": "not_evaluated",
        "reason": "no_approved_policy",
    }
    if not active:
        return result
    baseline = active.get("baseline")
    result.update(
        policy={
            "version": active["version"],
            "proposal_digest": active["digest"],
            "reviewed_at": active["reviewed_at"],
            "required_fields": active["rule"]["fields"],
            "max_age_days": active["rule"]["max_age_days"],
        },
        current={
            k: report[k]
            for k in ("as_of", "total", "complete", "gaps", "counts", "snapshot")
        },
        approved_snapshot=active["snapshot"],
        inputs_changed=active["snapshot"] != report["snapshot"],
    )
    if (
        not baseline
        or not active.get("reviewer")
        or active["reviewer"] == active["author"]
    ):
        return dict(result, reason="approval_evidence_missing")
    result["approval_baseline"] = {
        k: baseline[k] for k in ("as_of", "total", "complete", "gaps", "counts")
    }
    if not report["total"]:
        return dict(result, reason="no_open_records")
    result["change"] = {
        "total": report["total"] - baseline["total"],
        "gaps": report["gaps"] - baseline["gaps"],
        "counts": {
            k: count - baseline["counts"][k] for k, count in report["counts"].items()
        },
    }
    if report["gaps"]:
        return dict(result, status="blocked", reason="metadata_gaps")
    return dict(result, status="ready", reason="all_records_complete")


@router.get("/handoff")
def handoff(request: Request, response: Response, org: str = Depends(get_org_id)):
    """Read the current metadata handoff decision, never a security verdict."""
    _identity(request, org)
    response.headers["Cache-Control"] = "private, no-store"
    with _transaction() as db:
        policies, _, _ = _ledger(db, org)
        active = _active(policies)
        report = (
            _report(db, org, Rule.model_validate(active["rule"])) if active else None
        )
        return _handoff(active, report)


@router.get("")
def desk(request: Request, response: Response, org: str = Depends(get_org_id)):
    identity = _identity(request, org)
    response.headers["Cache-Control"] = "private, no-store"
    with _transaction() as db:
        policies, seq, head = _ledger(db, org)
        active = _active(policies)
        decisions = sorted(
            (p for p in policies.values() if p["status"] != "pending"),
            key=lambda p: p["reviewed_at"],
            reverse=True,
        )
        report = (
            _report(db, org, Rule.model_validate(active["rule"])) if active else None
        )
        return {
            **identity,
            "active": active,
            "pending": [p for p in policies.values() if p["status"] == "pending"],
            "history": decisions[:20],
            "events": seq,
            "ledger_head": head,
            "report": report,
            "handoff": _handoff(active, report),
        }


@router.post("/preview")
def preview(rule: Rule, request: Request, org: str = Depends(get_org_id)):
    _identity(request, org)
    with _transaction() as db:
        return _report(db, org, rule)


@router.post("/records")
def records(body: RecordPage, request: Request, org: str = Depends(get_org_id)):
    """Read one bounded slice. Never combine pages from different reports."""
    _identity(request, org)
    with _transaction() as db:
        return _report(db, org, body.rule, page=body)


def _check_snapshot(db, org, rule, snapshot):
    report = _report(db, org, rule)
    if not report["total"]:
        raise HTTPException(
            409, "No records available. Import inventory before proposing a rule."
        )
    if snapshot != report["snapshot"]:
        raise HTTPException(
            409, "The preview is stale. Refresh and preview the current records."
        )
    return report


@router.post("/proposals", status_code=201)
def propose(body: Proposal, request: Request, org: str = Depends(get_org_id)):
    identity = _identity(request, org)
    if not identity["can_propose"]:
        raise HTTPException(403, "A named policy author is required.")
    with _transaction(write=True) as db:
        policies, seq, previous = _ledger(db, org)
        pending = [p for p in policies.values() if p["status"] == "pending"]
        if len(pending) >= 25:
            raise HTTPException(409, "Review pending proposals before adding another.")
        active = _active(policies)
        rule = body.rule.model_dump()
        if any(p["rule"] == rule for p in [*pending, active] if p):
            raise HTTPException(409, "This rule is already pending or active.")
        _check_snapshot(db, org, body.rule, body.snapshot)
        version = len(policies) + 1
        policy = {
            "rule": rule,
            "snapshot": body.snapshot,
            "author": identity["actor"],
            "created_at": _now().isoformat(),
            "status": "pending",
            "reviewer": None,
            "reviewed_at": None,
            "reason": None,
        }
        digest = _append(db, org, seq, previous, version, "propose", policy)
        return dict(policy, version=version, digest=digest)


@router.post("/review")
def review(body: Review, request: Request, org: str = Depends(get_org_id)):
    identity = _identity(request, org)
    if not identity["can_review"]:
        raise HTTPException(403, "A named policy reviewer is required.")
    with _transaction(write=True) as db:
        policies, seq, previous = _ledger(db, org)
        policy = policies.get(body.version)
        if not policy or policy["digest"] != body.digest:
            raise HTTPException(404, "Proposal not found.")
        if policy["author"] == identity["actor"]:
            raise HTTPException(403, "A different person must review this proposal.")
        if policy["status"] != "pending":
            raise HTTPException(409, "This proposal has already been reviewed.")
        baseline = None
        if body.decision == "approved":
            active = _active(policies)
            if active and active["version"] > body.version:
                raise HTTPException(
                    409, "A later version is active. Reject and resubmit this proposal."
                )
            report = _check_snapshot(
                db, org, Rule.model_validate(policy["rule"]), policy["snapshot"]
            )
            # Capture the independent review, not client-supplied aggregates.
            # Keep excerpts and individual record values out of event history.
            baseline = {
                k: report[k] for k in ("as_of", "total", "complete", "gaps", "counts")
            }
        decision = {
            "status": body.decision,
            "reviewer": identity["actor"],
            "reviewed_at": _now().isoformat(),
            "reason": body.reason,
            "baseline": baseline,
        }
        _append(db, org, seq, previous, body.version, "review", decision)
        return {**policy, **decision}
