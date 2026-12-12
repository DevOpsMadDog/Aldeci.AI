"""Regression tests for concurrent SQLite marketplace initialization."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from core import marketplace


def test_concurrent_initialization_seeds_each_app_once(tmp_path, monkeypatch):
    db = str(tmp_path / "catalog.db")
    ready = Barrier(4)
    catalog = marketplace._BUILTIN_CATALOG

    class FirstSeed(dict):
        def __getitem__(self, key):
            # Synchronize while binding the first INSERT, after any ID lookup.
            # This reproduces the old read-then-insert race without sleeps.
            if key == "name":
                ready.wait(timeout=5)
            return super().__getitem__(key)

    monkeypatch.setattr(
        marketplace, "_BUILTIN_CATALOG", [FirstSeed(catalog[0]), *catalog[1:]]
    )
    with ThreadPoolExecutor(max_workers=ready.parties) as pool:
        markets = list(pool.map(marketplace.Marketplace, [db] * ready.parties))

    assert sorted(app.id for app in markets[0].list_apps()) == sorted(
        app["id"] for app in catalog
    )


def test_restart_preserves_existing_install_count(tmp_path):
    db = str(tmp_path / "catalog.db")
    market = marketplace.Marketplace(db)
    before = market.get_app("slack").install_count
    market.install_app("slack", "org-test", {}, "user-test")
    assert marketplace.Marketplace(db).get_app("slack").install_count == before + 1


def test_invalid_builtin_still_fails(tmp_path, monkeypatch):
    monkeypatch.setitem(marketplace._BUILTIN_CATALOG[0], "name", None)
    with pytest.raises(
        sqlite3.IntegrityError, match="NOT NULL constraint failed: catalog.name"
    ):
        marketplace.Marketplace(str(tmp_path / "catalog.db"))
