"""Exercise the isolated setup and teardown without starting a browser or API."""

import os
import shutil
import site
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("exit_code", [0, 17])
def test_private_setup_and_cleanup(tmp_path, exit_code):
    # Copy only the setup code, so even a broken runner cannot launch Playwright.
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "__init__.py").touch()
    runner = tests / "run_legacy_browser.py"
    shutil.copyfile(ROOT / "tests" / runner.name, runner)
    core = tmp_path / "suite-core/core"
    core.mkdir(parents=True)
    (core / "__init__.py").touch()
    for name in ("key_manager.py", "trustgraph_event_bus.py"):
        shutil.copyfile(ROOT / "suite-core/core" / name, core / name)

    stub = tmp_path / "suite-ui/aldeci-ui-new/node_modules/.bin/playwright"
    stub.parent.mkdir(parents=True)
    stub.write_text(
        """#!/bin/sh
set -eu
test "$1" = test
test "$FIXOPS_DATA_DIR" = "$HOME/data"
test "$TRUSTGRAPH_EVENT_BUS_DB" = "$FIXOPS_DATA_DIR/event_bus_queue.db"
test -s "$TRUSTGRAPH_EVENT_BUS_DB"
test -s "$FIXOPS_DATA_DIR/key_management.db"
exit "$2"
"""
    )
    stub.chmod(0o700)
    home = tmp_path / "home"
    home.mkdir()
    caller = tmp_path / "caller"
    caller.mkdir()
    result = subprocess.run(
        [sys.executable, str(runner), str(exit_code)],
        cwd=caller,
        env={
            "HOME": str(home),
            "PATH": os.defpath,
            "PYTHONUSERBASE": site.getuserbase(),
            "TRUSTGRAPH_EVENT_BUS_DB": str(caller / "shared.db"),
        },
        capture_output=True,
        timeout=15,
    )
    assert result.returncode == exit_code
    assert not list(caller.iterdir())
    assert not list(home.iterdir())
