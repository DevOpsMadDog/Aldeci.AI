"""Disposable local browser-test server. Start only from the QA runner with FD 3.

This module does not run on import, accept an existing data directory or write
identities into an operator's installation. New credentials only cross an
inherited process pipe. Never include this module in the runtime image.
"""

import json
import os
import secrets
import socket
import tempfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path


def main():
    import uvicorn

    # Same secure-root checks as an installation; /tmp is world-writable.
    with os.fdopen(3, "w") as channel, tempfile.TemporaryDirectory(
        dir=Path.home()
    ) as tmp:
        root = Path(tmp)
        data = root / "data"
        data.mkdir(mode=0o700)
        os.chdir(tmp)
        os.environ.update(
            FIXOPS_DATA_DIR=str(data),
            ALDECI_DATA_ROOT=str(data),
            FIXOPS_DATA_ROOT_ALLOWLIST=str(data),
            FIXOPS_API_TOKEN=secrets.token_urlsafe(48),
            FIXOPS_JWT_SECRET=secrets.token_urlsafe(48),
            FIXOPS_MODE="enterprise",
            FIXOPS_AIRGAP_MODE="enforced",
            FIXOPS_DISABLE_TELEMETRY="1",
            ALDECI_SEED_DEMO="0",
            OTEL_SDK_DISABLED="true",
            FIXOPS_USE_COUNCIL="0",
            ENVIRONMENT="production",
            HOME=tmp,
        )
        from core.key_manager import KeyManager
        from core.security_findings_engine import SecurityFindingsEngine

        engine = SecurityFindingsEngine(
            db_path=str(data / "security_findings_engine.db")
        )
        stamp = datetime.now(timezone.utc).isoformat()
        with closing(engine._conn()) as db, db:
            db.executemany(
                """INSERT INTO security_findings
                   (id, org_id, title, asset_id, source_tool, assigned_to, last_seen)
                   VALUES (?, 'local-qa', 'Inventory entry', 'qa-asset', 'inventory', ?, ?)""",
                [(f"qa-{i:05}", "ops" if i % 2 else "", stamp) for i in range(10000)],
            )
        identities = {}
        for user, role, scopes in (
            ("author", "security_analyst", ["read:findings", "metadata:propose"]),
            ("reviewer", "security_analyst", ["read:findings", "metadata:review"]),
            ("reader", "viewer", ["read:findings"]),
        ):
            _, key = KeyManager().create_key(
                user, user, role=role, org_id="local-qa", scopes=scopes
            )
            identities[user] = key
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            os.environ["FIXOPS_ALLOWED_ORIGINS"] = f"http://127.0.0.1:{port}"
            from apps.api.app import app

            channel.write(json.dumps({"port": port, "identities": identities}) + "\n")
            channel.flush()
            uvicorn.Server(uvicorn.Config(app, log_level="warning")).run(
                sockets=[listener]
            )


if __name__ == "__main__":
    main()
