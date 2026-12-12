"""Open findings for the console. All counters and rows use one read snapshot."""

import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from typing import Any, Optional

from apps.api.auth_deps import api_key_auth, require_scope
from apps.api.dependencies import get_org_id
from fastapi import APIRouter, Depends, HTTPException, Query, Response

router = APIRouter()


@router.get(
    "/api/v1/findings/console/assets",
    dependencies=[Depends(api_key_auth), Depends(require_scope("read:findings"))],
)
def asset_register(
    response: Response,
    org_id: str = Depends(get_org_id),
    q: str = Query("", max_length=120),
    unassigned: bool = Query(False),
    limit: int = Query(25, ge=1, le=100),
    offset: int = Query(0, ge=0, le=2147483647),
) -> dict[str, Any]:
    """Group imported open records by asset, retaining whole groups with gaps."""
    from apps.api.findings_wave_b_router import _engine_lock, _engines
    from core.console_asset_register import read_asset_register
    from core.security_findings_engine import _default_db

    # Do not construct an engine on a cold read: it initializes and backfills.
    with _engine_lock:
        engine = _engines.get("findings")
        path = engine.db_path if engine is not None else _default_db()
    response.headers["Cache-Control"] = "private, no-store"
    try:
        return read_asset_register(path, org_id, q, unassigned, limit, offset)
    except sqlite3.Error as exc:
        raise HTTPException(503, "Record metadata unavailable.") from exc


@router.get(
    "/api/v1/findings/console/open",
    dependencies=[Depends(api_key_auth), Depends(require_scope("read:findings"))],
)
def open_portfolio(
    org_id: str = Depends(get_org_id),
    asset: Optional[list[str]] = Query(None, max_length=100),
    severity: Optional[str] = Query(None, max_length=64),
    q: str = Query("", max_length=150),
    limit: int = Query(25, ge=0, le=100),
    offset: int = Query(0, ge=0, le=2147483647),
) -> dict[str, Any]:
    """Summarize the entire filtered queue; return at most one page of rows."""
    from apps.api.findings_wave_b_router import _findings_engine

    return read_portfolio(_findings_engine(), org_id, asset, severity, q, limit, offset)


def read_portfolio(engine, org_id, assets, severity, query, limit, offset):
    terms = ["org_id = ?", "status = 'open'"]
    args = [org_id]
    if assets:
        terms.append("asset_id IN (" + ",".join("?" for _ in assets) + ")")
        args.extend(assets)
    if severity:
        terms.append("lower(severity) = lower(?)")
        args.append(severity)
    if query.strip():
        terms.append(
            "(instr(lower(title), lower(?)) OR instr(lower(asset_id), lower(?)) "
            "OR instr(lower(cve_id), lower(?)) OR instr(lower(package_name), lower(?)))"
        )
        args.extend([query.strip()] * 4)
    scope = " FROM security_findings WHERE " + " AND ".join(terms)
    with closing(engine._conn()) as db:
        db.execute("BEGIN")
        totals = dict(
            db.execute(
                """SELECT count(*) AS total,
                count(DISTINCT NULLIF(asset_id, '')) AS asset_count,
                count(NULLIF(exploitability, '')) AS assessed,
                count(CASE WHEN exploitability_confidence = 'measured' THEN 1 END) AS measured,
                count(CASE WHEN exploitability_confidence = 'estimated' THEN 1 END) AS estimated,
                count(NULLIF(reachability_verdict, '')) AS analysed,
                count(CASE WHEN reachability_verdict = 'undetermined' THEN 1 END) AS undetermined,
                count(CASE WHEN reachability_verdict = 'reachable' THEN 1 END) AS reachable,
                count(CASE WHEN reachability_verdict = 'unreachable' THEN 1 END) AS unreachable,
                count(CASE WHEN reachability_evidence = 'symbol' AND reachability_verdict != ''
                           THEN 1 END) AS by_symbol,
                count(CASE WHEN reachability_evidence != '' AND reachability_verdict != ''
                           THEN 1 END) AS with_method
                """
                + scope,
                args,
            ).fetchone()
        )
        snapshot = datetime.now(timezone.utc).isoformat()
        severity_counts = dict(
            db.execute(
                "SELECT lower(severity), count(*)"
                + scope
                + " GROUP BY lower(severity)",
                args,
            )
        )
        verdict_counts = dict(
            db.execute(
                "SELECT exploitability, count(*)" + scope + " GROUP BY exploitability",
                args,
            )
        )
        top_assets = [
            dict(row)
            for row in db.execute(
                """SELECT asset_id, count(*) AS total,
                count(CASE WHEN lower(severity) = 'critical' THEN 1 END) AS critical,
                count(CASE WHEN lower(severity) = 'high' THEN 1 END) AS high,
                count(CASE WHEN lower(severity) = 'medium' THEN 1 END) AS medium,
                count(CASE WHEN lower(severity) = 'low' THEN 1 END) AS low"""
                + scope
                + " GROUP BY asset_id ORDER BY total DESC, asset_id LIMIT 5",
                args,
            )
        ]
        rows = []
        if limit:
            rows = [
                dict(row)
                for row in db.execute(
                    """SELECT id, title, asset_id, package_name, cve_id, severity, status,
                    exploitability, exploitability_confidence, reachability_verdict,
                    epss_score, kev_listed, source_tool, created_at"""
                    + scope
                    + " ORDER BY created_at DESC, id ASC LIMIT ? OFFSET ?",
                    [*args, limit, offset],
                )
            ]
    return {
        **totals,
        "as_of": snapshot,
        "by_severity": severity_counts,
        "by_verdict": verdict_counts,
        "top_assets": top_assets,
        "findings": rows,
        "limit": limit,
        "offset": offset,
    }
