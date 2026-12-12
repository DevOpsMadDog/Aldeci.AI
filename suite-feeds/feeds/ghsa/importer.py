"""GitHub Advisory Database (GHSA) importer.

Source (public, no API key): https://github.com/github/advisory-database
Only GitHub-reviewed advisories are imported
(``advisories/github-reviewed/YYYY/MM/GHSA-xxxx-xxxx-xxxx/GHSA-xxxx-xxxx-xxxx.json``).
Each file is an OSV-format document.

Fetch strategy:
  1. ``local_path`` — an operator-supplied checkout (air-gapped / sneakernet).
     The path must sit inside an allowlisted root (see ``_allowed_roots``).
  2. ``git clone --depth 1`` into a temp dir.
  3. Fallback: the ``main`` branch tarball over HTTPS.

Stored shape (keyed by ``ghsa_id``)::

    {
        "ghsa_id", "cve_alias", "aliases", "summary", "details", "severity",
        "cvss_vectors", "ecosystems", "packages", "affected", "references",
        "cwe_ids", "published", "modified", "withdrawn", "imported_at",
    }

DB: data/ghsa.db, table ``ghsa_advisories`` (PersistentDict)
"""

from __future__ import annotations

import io
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger(__name__)

GHSA_REPO_URL = "https://github.com/github/advisory-database.git"
GHSA_TARBALL_URL = (
    "https://codeload.github.com/github/advisory-database/tar.gz/refs/heads/main"
)
DOWNLOAD_TIMEOUT = 600.0
REVIEWED_PREFIX = "advisories/github-reviewed/"

_HERE = Path(__file__).resolve()
_PROJECT_ROOT = _HERE.parents[3]  # suite-feeds/feeds/ghsa -> project root
_DB_PATH = _PROJECT_ROOT / "data" / "ghsa.db"
_TABLE = "ghsa_advisories"

_GHSA_ID_RE = re.compile(r"^GHSA(-[0-9a-z]{4}){3}$", re.IGNORECASE)
_GHSA_FILE_RE = re.compile(
    r"GHSA-[0-9a-z]{4}-[0-9a-z]{4}-[0-9a-z]{4}\.json$", re.IGNORECASE
)
_CVE_RE = re.compile(r"^CVE-\d{4}-\d{4,}$", re.IGNORECASE)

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
            _store = PersistentDict(_TABLE, db_path=str(_DB_PATH))
        except TypeError:
            _store = PersistentDict(_TABLE)
    return _store


# ---------------------------------------------------------------------------
# Field helpers
# ---------------------------------------------------------------------------


def _extract_cve_alias(aliases: Any) -> str:
    """Return the first CVE id in *aliases* (upper-cased) or ``""``."""
    if not isinstance(aliases, list):
        return ""
    for alias in aliases:
        if isinstance(alias, str) and _CVE_RE.match(alias.strip()):
            return alias.strip().upper()
    return ""


def _extract_severity(doc: Dict[str, Any]) -> str:
    """GitHub severity label (low|moderate|high|critical) or ``"unknown"``."""
    ds = doc.get("database_specific") if isinstance(doc, dict) else None
    if isinstance(ds, dict):
        sev = ds.get("severity")
        if isinstance(sev, str) and sev.strip():
            return sev.strip().lower()
    return "unknown"


def _flatten_range(ranges: Any) -> Tuple[str, str]:
    """Flatten OSV ``ranges`` into (vulnerable_expr, patched_versions)."""
    if not isinstance(ranges, list) or not ranges:
        return "", ""
    vuln_parts: List[str] = []
    fixed_parts: List[str] = []
    for rng in ranges:
        if not isinstance(rng, dict):
            continue
        for event in rng.get("events") or []:
            if not isinstance(event, dict):
                continue
            for key in ("introduced", "fixed", "last_affected", "limit"):
                if key in event and event[key] is not None:
                    vuln_parts.append(f"{key}={event[key]}")
                    if key == "fixed":
                        fixed_parts.append(str(event[key]))
    return ", ".join(vuln_parts), ", ".join(fixed_parts)


def _is_reviewed_advisory(path: str) -> bool:
    """True iff *path* is a GitHub-reviewed GHSA JSON file inside the repo."""
    norm = str(path).replace("\\", "/")
    if REVIEWED_PREFIX not in norm and not norm.startswith(REVIEWED_PREFIX.rstrip("/")):
        return False
    return bool(_GHSA_FILE_RE.search(norm.rsplit("/", 1)[-1]))


def parse_advisory(doc: Any) -> Optional[Dict[str, Any]]:
    """Normalise an OSV-format GHSA document. Returns None if it is not one."""
    if not isinstance(doc, dict):
        return None
    ghsa_id = doc.get("id")
    if not isinstance(ghsa_id, str) or not ghsa_id.upper().startswith("GHSA-"):
        return None

    aliases = doc.get("aliases") if isinstance(doc.get("aliases"), list) else []
    affected_rows: List[Dict[str, Any]] = []
    ecosystems: List[str] = []
    packages: List[str] = []
    for aff in doc.get("affected") or []:
        if not isinstance(aff, dict):
            continue
        pkg = aff.get("package") if isinstance(aff.get("package"), dict) else {}
        eco = str(pkg.get("ecosystem") or "")
        name = str(pkg.get("name") or "")
        vuln, fixed = _flatten_range(aff.get("ranges"))
        affected_rows.append(
            {
                "ecosystem": eco,
                "package_name": name,
                "vulnerable_version_range": vuln,
                "patched_versions": fixed,
                "versions": list(aff.get("versions") or []),
            }
        )
        if eco and eco not in ecosystems:
            ecosystems.append(eco)
        if name and name not in packages:
            packages.append(name)

    ds = (
        doc.get("database_specific")
        if isinstance(doc.get("database_specific"), dict)
        else {}
    )
    cvss_vectors = [
        s.get("score")
        for s in (doc.get("severity") or [])
        if isinstance(s, dict) and s.get("score")
    ]
    references = [
        r.get("url")
        for r in (doc.get("references") or [])
        if isinstance(r, dict) and r.get("url")
    ]

    return {
        "ghsa_id": ghsa_id,
        "cve_alias": _extract_cve_alias(aliases),
        "aliases": aliases,
        "summary": str(doc.get("summary") or ""),
        "details": str(doc.get("details") or ""),
        "severity": _extract_severity(doc),
        "cvss_vectors": cvss_vectors,
        "ecosystems": ecosystems,
        "packages": packages,
        "affected": affected_rows,
        "references": references,
        "cwe_ids": list(ds.get("cwe_ids") or []),
        "published": doc.get("published"),
        "modified": doc.get("modified"),
        "withdrawn": doc.get("withdrawn"),
        "imported_at": datetime.now(timezone.utc).isoformat(),
    }


# ---------------------------------------------------------------------------
# local_path allowlist (prevents arbitrary filesystem reads via the API)
# ---------------------------------------------------------------------------


def _allowed_roots() -> List[Path]:
    roots = [_PROJECT_ROOT / "data", Path(tempfile.gettempdir()), Path("/tmp")]
    data_dir = os.environ.get("FIXOPS_DATA_DIR")
    if data_dir:
        roots.append(Path(data_dir))
    for extra in (os.environ.get("FIXOPS_GHSA_ALLOWED_ROOTS") or "").split(os.pathsep):
        if extra.strip():
            roots.append(Path(extra.strip()))
    return [r.resolve() for r in roots]


def _validate_local_path(local_path: str) -> Path:
    if "\x00" in local_path:
        raise ValueError("local_path contains a null byte")
    resolved = Path(local_path).expanduser().resolve()
    for root in _allowed_roots():
        if resolved == root or root in resolved.parents:
            return resolved
    raise ValueError(
        f"local_path {local_path!r} is outside the allowlisted roots "
        "(project data/, the temp dir, FIXOPS_DATA_DIR, FIXOPS_GHSA_ALLOWED_ROOTS)"
    )


# ---------------------------------------------------------------------------
# Fetch + walk
# ---------------------------------------------------------------------------


def _iter_checkout(root: Path) -> Iterable[Dict[str, Any]]:
    base = root / "advisories" / "github-reviewed"
    if not base.is_dir():
        raise FileNotFoundError(f"No advisories/github-reviewed directory under {root}")
    for path in base.rglob("GHSA-*.json"):
        rel = path.relative_to(root).as_posix()
        if not _is_reviewed_advisory(rel):
            continue
        try:
            yield json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            logger.debug("ghsa: skipping unreadable %s: %s", rel, exc)


def _iter_tarball(data: bytes) -> Iterable[Dict[str, Any]]:
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        for member in tar:
            if not member.isfile():
                continue
            # strip the leading "advisory-database-main/" component
            rel = member.name.split("/", 1)[-1]
            if not _is_reviewed_advisory(rel):
                continue
            fh = tar.extractfile(member)
            if fh is None:
                continue
            try:
                yield json.loads(fh.read().decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue


def _store_all(docs: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    store = _get_store()
    by_eco: Dict[str, int] = {}
    by_sev: Dict[str, int] = {}
    imported = with_cve = withdrawn = 0
    for doc in docs:
        adv = parse_advisory(doc)
        if adv is None:
            continue
        if adv.get("withdrawn"):
            withdrawn += 1
            store.pop(adv["ghsa_id"], None) if hasattr(store, "pop") else None
            continue
        store[adv["ghsa_id"]] = adv
        imported += 1
        if adv["cve_alias"]:
            with_cve += 1
        by_sev[adv["severity"]] = by_sev.get(adv["severity"], 0) + 1
        for eco in adv["ecosystems"]:
            by_eco[eco] = by_eco.get(eco, 0) + 1
    return {
        "advisories_imported": imported,
        "with_cve_alias": with_cve,
        "withdrawn_skipped": withdrawn,
        "by_ecosystem": by_eco,
        "by_severity": by_sev,
    }


def run_import(
    local_path: Optional[str] = None, timeout: float = DOWNLOAD_TIMEOUT
) -> Dict[str, Any]:
    """Import every GitHub-reviewed advisory. Returns counts + source metadata."""
    started = datetime.now(timezone.utc).isoformat()
    if local_path:
        root = _validate_local_path(local_path)
        result = _store_all(_iter_checkout(root))
        result.update(
            {"source": "local_path", "local_path": str(root), "started_at": started}
        )
        return result

    from feeds import assert_feeds_egress_allowed

    assert_feeds_egress_allowed("ghsa")
    git = shutil.which("git")
    if git:
        tmp = Path(tempfile.mkdtemp(prefix="ghsa-"))
        try:
            subprocess.run(
                [
                    git,
                    "clone",
                    "--depth",
                    "1",
                    "--filter=blob:none",
                    GHSA_REPO_URL,
                    str(tmp / "repo"),
                ],
                check=True,
                timeout=timeout,
                capture_output=True,
            )
            result = _store_all(_iter_checkout(tmp / "repo"))
            result.update(
                {"source": "git", "url": GHSA_REPO_URL, "started_at": started}
            )
            return result
        except (subprocess.SubprocessError, OSError) as exc:
            logger.warning("ghsa: git clone failed (%s) — falling back to tarball", exc)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    import httpx

    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        resp = client.get(GHSA_TARBALL_URL)
        resp.raise_for_status()
        result = _store_all(_iter_tarball(resp.content))
    result.update({"source": "tarball", "url": GHSA_TARBALL_URL, "started_at": started})
    return result


# ---------------------------------------------------------------------------
# Query helpers
# ---------------------------------------------------------------------------


def _severity_filter(severity: Optional[str]) -> Optional[set]:
    if not severity:
        return None
    raw = severity.strip().lower()
    if raw in ("high+critical", "high+"):
        return {"high", "critical"}
    return {s.strip() for s in re.split(r"[,+]", raw) if s.strip()}


def list_advisories(
    id: Optional[str] = None,  # noqa: A002 — mirrors the API query param
    cve_id: Optional[str] = None,
    ecosystem: Optional[str] = None,
    package: Optional[str] = None,
    severity: Optional[str] = None,
    limit: int = 500,
    offset: int = 0,
) -> List[Dict[str, Any]]:
    """Return advisories from the local store matching all supplied filters."""
    sev_set = _severity_filter(severity)
    want_id = id.strip().upper() if id else None
    want_cve = cve_id.strip().upper() if cve_id else None
    want_eco = ecosystem.strip().lower() if ecosystem else None
    want_pkg = package.strip().lower() if package else None

    results: List[Dict[str, Any]] = []
    for adv in _get_store().values():
        if not isinstance(adv, dict):
            continue
        if want_id and str(adv.get("ghsa_id", "")).upper() != want_id:
            continue
        if want_cve:
            aliases = {str(a).upper() for a in adv.get("aliases") or []}
            if (
                str(adv.get("cve_alias", "")).upper() != want_cve
                and want_cve not in aliases
            ):
                continue
        if want_eco and want_eco not in {
            str(e).lower() for e in adv.get("ecosystems") or []
        }:
            continue
        if want_pkg and want_pkg not in {
            str(p).lower() for p in adv.get("packages") or []
        }:
            continue
        if sev_set and str(adv.get("severity", "")).lower() not in sev_set:
            continue
        results.append(adv)
    return results[offset : offset + limit]


def total_count() -> int:
    return len(_get_store())


def get_store_stats() -> Dict[str, Any]:
    by_eco: Dict[str, int] = {}
    by_sev: Dict[str, int] = {}
    total = with_cve = 0
    for adv in _get_store().values():
        if not isinstance(adv, dict):
            continue
        total += 1
        if adv.get("cve_alias"):
            with_cve += 1
        sev = adv.get("severity", "unknown")
        by_sev[sev] = by_sev.get(sev, 0) + 1
        for eco in adv.get("ecosystems") or []:
            by_eco[eco] = by_eco.get(eco, 0) + 1
    return {
        "total": total,
        "with_cve_alias": with_cve,
        "by_ecosystem": by_eco,
        "by_severity": by_sev,
    }
