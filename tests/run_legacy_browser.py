"""Run the legacy browser suite with a private database and real local identities.

Run from repo root after npm ci and Chromium installation. Arguments after
the filename go to Playwright. Never reuse a running API or frontend.
"""

import os
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "suite-ui" / "aldeci-ui-new"
SUITES = (
    "suite-api",
    "suite-core",
    "suite-attack",
    "suite-feeds",
    "suite-evidence-risk",
    "suite-integrations",
    ".",
)


def main():
    home = Path.home()
    with tempfile.TemporaryDirectory(dir=home, prefix=".aldeci-legacy-qa-") as temp:
        data = Path(temp) / "data"
        data.mkdir(mode=0o700)
        # Neither server needs credentials, accounts or storage from an
        # existing installation. Let Playwright use the installed Chromium.
        env = {
            k: os.environ[k]
            for k in ("PATH", "CI", "LANG", "PLAYWRIGHT_BROWSERS_PATH")
            if k in os.environ
        }
        env.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(home / ".cache/ms-playwright"))
        env.update(
            HOME=temp,
            PYTHONUSERBASE=os.environ.get("PYTHONUSERBASE", str(home / ".local")),
            PYTHONPATH=os.pathsep.join(str(ROOT / s) for s in SUITES),
            FIXOPS_DATA_DIR=str(data),
            TRUSTGRAPH_EVENT_BUS_DB=str(data / "event_bus_queue.db"),
            ALDECI_DATA_ROOT=str(data),
            FIXOPS_DATA_ROOT_ALLOWLIST=str(data),
            FIXOPS_USERS_DB=str(data / "users.db"),
            FIXOPS_API_TOKEN=secrets.token_urlsafe(48),
            FIXOPS_JWT_SECRET=secrets.token_urlsafe(48),
            FIXOPS_MODE="enterprise",
            FIXOPS_DISABLE_TELEMETRY="1",
            FIXOPS_DISABLE_RATE_LIMIT="1",
            OTEL_SDK_DISABLED="true",
            ALDECI_SEED_DEMO="0",
            FIXOPS_USE_COUNCIL="0",
            FIXOPS_AIRGAP_MODE="enforced",
            FIXOPS_ALLOWED_ORIGINS="http://localhost:15173",
            SWEEP_BASE_URL="http://localhost:15173",
            ALDECI_LEGACY_FIXTURE="1",
            VITE_LEGACY_UI="1",
            VITE_API_URL="http://127.0.0.1:18080",
            VITE_DEV_AUTH_BYPASS="0",
            VITE_API_KEY="",
        )
        # Importing KeyManager can initialize the process-wide TrustGraph
        # queue. Start a fresh interpreter inside the private environment so
        # neither imports nor relative SQLite paths touch the caller's store.
        return subprocess.call(
            [
                sys.executable,
                "-c",
                "from tests.run_legacy_browser import _launch; _launch()",
                *sys.argv[1:],
            ],
            cwd=data,
            env=env,
        )


def _launch():
    from core.key_manager import KeyManager

    manager = KeyManager(str(Path(os.environ["FIXOPS_DATA_DIR"]) / "key_management.db"))
    env = os.environ.copy()
    for role, scopes in (
        ("admin", ["admin:all"]),
        ("developer", ["read:findings"]),
    ):
        _, key = manager.create_key(
            "local-qa-" + role, "Local browser QA", role=role, scopes=scopes
        )
        env["ALDECI_E2E_" + role.upper() + "_KEY"] = key

    # Replace the setup process so no SQLite handles outlive the fixture.
    os.chdir(UI)
    playwright = "node_modules/.bin/playwright"
    os.execve(playwright, [playwright, "test", *sys.argv[1:]], env)


if __name__ == "__main__":
    sys.exit(main())
