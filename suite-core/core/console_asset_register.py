"""Read-only asset groups from the labels on existing open records."""

import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from core.record_labels import record_label
from core.record_lineage import _utc_seen

DETAIL_LIMIT = 10

# Mark groups with gaps before filtering. Selecting only unassigned records
# would lose both the assigned count and the owners of partially assigned assets.
_QUERY = """
WITH labels AS (
    SELECT label(asset_id) AS asset, label(assigned_to) AS owner,
           label(source_tool) AS source, last_seen
    FROM security_findings
    WHERE org_id = :org AND status = 'open'
), flagged AS (
    SELECT *, max(owner IS NULL) OVER (PARTITION BY asset) AS has_gap
    FROM labels
    WHERE :q = '' OR instr(fold(asset), :q) > 0
), filtered AS (
    SELECT * FROM flagged WHERE :unassigned = 0 OR has_gap
), summary AS (
    SELECT count(*) AS record_total, count(*) - count(owner) AS unassigned_total,
           count(*) - count(asset) AS unlinked_records,
           count(DISTINCT asset) AS assets, count(DISTINCT owner) AS owners,
           count(DISTINCT source) AS sources
    FROM filtered
), page AS (
    SELECT asset, count(*) AS records, count(*) - count(owner) AS unassigned,
           count(*) - count(source) AS missing_source_records,
           count(DISTINCT owner) AS owner_count, count(DISTINCT source) AS source_count,
           max(utc_seen(last_seen)) AS last_seen
    FROM filtered GROUP BY asset
    ORDER BY records DESC, asset LIMIT :limit OFFSET :offset
), members AS (
    SELECT f.asset, f.owner, f.source
    FROM filtered f JOIN page p ON p.asset IS f.asset
), counts AS (
    SELECT asset, 'owner' AS kind, owner AS name, count(*) AS n
    FROM members WHERE owner IS NOT NULL GROUP BY asset, owner
    UNION ALL
    SELECT asset, 'source', source, count(*) FROM members GROUP BY asset, source
), ranked AS (
    SELECT *, row_number() OVER (
        PARTITION BY asset, kind ORDER BY n DESC, name
    ) AS position FROM counts
)
SELECT summary.*, page.*, ranked.kind, ranked.name, ranked.n
FROM summary LEFT JOIN page ON 1
LEFT JOIN ranked ON ranked.asset IS page.asset AND ranked.position <= :details
ORDER BY page.records DESC, page.asset, ranked.kind, ranked.position
"""


def read_asset_register(path, org_id, q, unassigned, limit, offset):
    """Read one snapshot; named label counts exclude the missing-label group."""
    params = dict(
        org=org_id,
        q=q.strip().casefold(),
        unassigned=unassigned,
        limit=limit,
        offset=offset,
        details=DETAIL_LIMIT,
    )
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.create_function("label", 1, record_label, deterministic=True)
        db.create_function(
            "fold", 1, lambda text: (text or "").casefold(), deterministic=True
        )
        db.create_function("utc_seen", 1, _utc_seen, deterministic=True)
        db.execute("BEGIN")
        snapshot = datetime.now(timezone.utc).isoformat()
        result = db.execute(_QUERY, params).fetchall()

    # The summary survives an out-of-range page via LEFT JOIN. Distinguish it
    # from the real group of records whose normalized asset label is missing.
    summary = result[0]
    rows = {}
    fields = (
        "asset",
        "records",
        "unassigned",
        "owner_count",
        "source_count",
        "missing_source_records",
        "last_seen",
    )
    for row in result:
        if row["records"] is None:
            continue
        asset = row["asset"]
        if asset not in rows:
            rows[asset] = {key: row[key] for key in fields}
            rows[asset].update(owners=[], sources=[])
        kind = row["kind"]
        rows[asset][kind + "s"].append({kind: row["name"], "records": row["n"]})
    return {
        "as_of": snapshot,
        "total": summary["assets"] + int(summary["unlinked_records"] > 0),
        "assets": summary["assets"],
        "owners": summary["owners"],
        "sources": summary["sources"],
        "records": summary["record_total"],
        "unassigned": summary["unassigned_total"],
        "unlinked_records": summary["unlinked_records"],
        "limit": limit,
        "offset": offset,
        "rows": list(rows.values()),
    }
