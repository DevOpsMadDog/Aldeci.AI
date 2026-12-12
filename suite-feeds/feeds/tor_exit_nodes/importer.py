"""Tor exit-node list importer.

Source (public, no API key): https://check.torproject.org/torbulkexitlist
Format: plain text, one IPv4/IPv6 address per line. ``#`` comments and blank
lines are skipped.

Replace semantics: every import is a full replacement of the stored set, so
IPs that drop off the upstream list are removed.

Stored shape (keyed by IP)::

    {"ip": "1.2.3.4", "imported_at": "<iso8601>"}

DB: data/tor_exit_nodes.db (PersistentDict)
"""

from __future__ import annotations

import ipaddress
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx
from feeds import assert_feeds_egress_allowed

logger = logging.getLogger(__name__)

TOR_BULK_EXIT_LIST_URL = "https://check.torproject.org/torbulkexitlist"
DOWNLOAD_TIMEOUT = 60.0

_HERE = Path(__file__).resolve()
_PROJECT_ROOT = _HERE.parents[3]  # suite-feeds/feeds/tor_exit_nodes -> project root
_DB_PATH = _PROJECT_ROOT / "data" / "tor_exit_nodes.db"

_store = None


def _get_store():
    global _store
    if _store is None:
        try:
            suite_core = str(_PROJECT_ROOT / "suite-core")
            if suite_core not in sys.path:
                sys.path.insert(0, suite_core)
            from core.persistent_store import PersistentDict
        except ImportError:
            from collections import (
                UserDict as PersistentDict,  # type: ignore[assignment]
            )

        _DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        try:
            _store = PersistentDict("tor_exit_nodes", db_path=str(_DB_PATH))
        except TypeError:
            _store = PersistentDict("tor_exit_nodes")
    return _store


def parse_exit_list(text: str) -> List[str]:
    """Parse the bulk exit list into a de-duplicated, order-preserving IP list.

    Comment lines, blank lines and anything that is not a valid IP address are
    skipped.
    """
    seen: set = set()
    ips: List[str] = []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        token = line.split()[0]
        try:
            ip = str(ipaddress.ip_address(token))
        except ValueError:
            logger.debug("tor_exit_nodes: skipping invalid IP %r", token)
            continue
        if ip not in seen:
            seen.add(ip)
            ips.append(ip)
    return ips


def _replace_all(ips: List[str]) -> int:
    """Replace the stored exit-node set with *ips*. Returns the stored count."""
    store = _get_store()
    now = datetime.now(timezone.utc).isoformat()
    fresh = set(ips)
    for key in [k for k in list(store.keys()) if k not in fresh]:
        try:
            del store[key]
        except Exception:  # noqa: BLE001
            pass
    for ip in ips:
        store[ip] = {"ip": ip, "imported_at": now}
    return len(fresh)


def run_import(
    url: str = TOR_BULK_EXIT_LIST_URL,
    timeout: float = DOWNLOAD_TIMEOUT,
) -> Dict[str, Any]:
    """Fetch the live exit list and replace the store. Returns a summary."""
    assert_feeds_egress_allowed("tor_exit_nodes")
    logger.info("Fetching Tor bulk exit list from %s", url)
    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        resp = client.get(url)
        resp.raise_for_status()
        ips = parse_exit_list(resp.text)
    count = _replace_all(ips)
    imported_at = datetime.now(timezone.utc).isoformat()
    logger.info("Tor exit nodes: stored %d IPs", count)
    return {"ips": count, "imported_at": imported_at, "source_url": url}


def list_exit_ips(limit: int = 1000, offset: int = 0) -> List[str]:
    """Return stored exit-node IPs (sorted, paginated)."""
    keys = sorted(str(k) for k in _get_store().keys())
    return keys[offset : offset + limit]


def check_ip(ip: str) -> Optional[Dict[str, Any]]:
    """Return the stored record for *ip*, or None if it is not a known exit node."""
    if not ip:
        return None
    try:
        key = str(ipaddress.ip_address(ip.strip()))
    except ValueError:
        return None
    entry = _get_store().get(key)
    return entry if isinstance(entry, dict) else None


def total_count() -> int:
    return len(_get_store())


def get_store_stats() -> Dict[str, Any]:
    store = _get_store()
    v4 = v6 = 0
    last = ""
    for entry in store.values():
        if not isinstance(entry, dict):
            continue
        try:
            if ipaddress.ip_address(entry.get("ip", "")).version == 4:
                v4 += 1
            else:
                v6 += 1
        except ValueError:
            continue
        last = max(last, entry.get("imported_at") or "")
    return {"total": v4 + v6, "ipv4": v4, "ipv6": v6, "last_imported_at": last or None}
