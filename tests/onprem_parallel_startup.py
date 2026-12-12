"""Rehearse SQLite startup without application data or network operations.

Run from the checkout: PYTHONPATH=suite-core python tests/onprem_parallel_startup.py
"""

import multiprocessing
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from time import monotonic

WORKERS = 6
ROUNDS = 10
STORES = 7


def start(root, barrier):
    os.chdir(root)
    os.environ["FIXOPS_DATA_DIR"] = str(root)
    from core import notifications
    from core.analytics_db import AnalyticsDB
    from core.audit_db import AuditDB
    from core.inventory_db import InventoryDB
    from core.report_db import ReportDB
    from core.secrets_db import SecretsDB
    from core.workflow_db import WorkflowDB

    stores = (
        InventoryDB,
        AuditDB,
        AnalyticsDB,
        SecretsDB,
        WorkflowDB,
        ReportDB,
        notifications._get_db,
    )
    for number in range(ROUNDS):
        for factory in stores:
            barrier.wait(timeout=30)
            db = factory(str(root / str(number) / (factory.__name__ + ".db")))
            if isinstance(db, sqlite3.Connection):
                db.close()


def main():
    context = multiprocessing.get_context("spawn")
    barrier = context.Barrier(WORKERS)
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp).resolve()
        for number in range(ROUNDS):
            (root / str(number)).mkdir()
        workers = [
            context.Process(target=start, args=(root, barrier)) for _ in range(WORKERS)
        ]
        try:
            deadline = monotonic() + 120
            for worker in workers:
                worker.start()
            for worker in workers:
                worker.join(timeout=max(0, deadline - monotonic()))
                if worker.exitcode != 0:
                    raise RuntimeError("Concurrent startup failed or timed out")
        finally:
            for worker in workers:
                if worker.is_alive():
                    worker.kill()
                if worker.pid is not None:
                    worker.join()
        checked = 0
        for number in range(ROUNDS):
            files = list((root / str(number)).glob("*.db"))
            if len(files) != STORES:
                raise RuntimeError("Missing database")
            for path in files:
                with closing(sqlite3.connect(path)) as db:
                    check = db.execute("PRAGMA integrity_check").fetchall()
                    if check != [("ok",)]:
                        raise RuntimeError(f"Integrity check failed: {path.name}")
                    checked += 1
        print(f"{checked * WORKERS} initializations; {checked} integrity checks passed")


if __name__ == "__main__":
    main()
