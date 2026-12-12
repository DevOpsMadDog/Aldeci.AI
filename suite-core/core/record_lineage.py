"""Read a bounded page of recorded source, asset and owner labels."""

import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from core.record_labels import record_label


def _utc_seen(value):
    """Normalize before MAX so offsets compare by instant, not local time."""
    if not isinstance(value, str):
        return None
    try:
        value = value.strip()
        if value.endswith("Z"):
            value = value[:-1] + "+00:00"
        seen = datetime.fromisoformat(value)
        if seen.tzinfo is None:
            seen = seen.replace(tzinfo=timezone.utc)
        return seen.astimezone(timezone.utc).isoformat()
    except (ValueError, OverflowError):
        return None


_QUERY = """
WITH labels AS (
    SELECT label(source_tool) AS source, label(asset_id) AS asset,
           label(assigned_to) AS owner, last_seen
    FROM security_findings
    WHERE org_id = :org AND status = 'open'
), grouped AS (
    SELECT source, asset, owner, count(*) AS records, max(utc_seen(last_seen)) AS last_seen
    FROM labels
    WHERE (:unassigned = 0 OR owner IS NULL)
      AND (:q = '' OR instr(lower(source), lower(:q))
                   OR instr(lower(asset), lower(:q))
                   OR instr(lower(owner), lower(:q)))
    GROUP BY source, asset, owner
), summary AS (
    SELECT coalesce(sum(records), 0) AS total, count(*) AS groups,
           coalesce(sum(CASE WHEN owner IS NULL THEN records END), 0) AS unassigned,
           count(DISTINCT source) AS sources, count(DISTINCT asset) AS assets,
           count(DISTINCT owner) AS owners
    FROM grouped
), page AS (
    SELECT * FROM grouped
    ORDER BY records DESC, source, asset, owner LIMIT :limit OFFSET :offset
)
SELECT summary.*, page.* FROM summary LEFT JOIN page ON 1
ORDER BY records DESC, source, asset, owner
"""


def read_lineage(path, org_id, q, unassigned, limit, offset):
    params = dict(
        org=org_id, q=q.strip(), unassigned=unassigned, limit=limit, offset=offset
    )
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.create_function("label", 1, record_label, deterministic=True)
        db.create_function("utc_seen", 1, _utc_seen, deterministic=True)
        db.execute("BEGIN")
        snapshot = datetime.now(timezone.utc).isoformat()
        result = db.execute(_QUERY, params).fetchall()

    # LEFT JOIN preserves the summary even for an empty or out-of-range page.
    totals = ("total", "groups", "unassigned", "sources", "assets", "owners")
    fields = ("source", "asset", "owner", "records", "last_seen")
    return {
        "as_of": snapshot,
        **{key: result[0][key] for key in totals},
        "limit": limit,
        "offset": offset,
        "rows": [
            {key: row[key] for key in fields}
            for row in result
            if row["records"] is not None
        ],
    }
