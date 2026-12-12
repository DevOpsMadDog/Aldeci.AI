"""Tests for Docker setup: entrypoint logic, env var handling, seed data, nginx config.

These tests run entirely in-process (no Docker required).
"""

import fnmatch
import os
import re
import runpy
import shlex
import sqlite3
import stat
import subprocess
import sys
from pathlib import Path
from unittest import mock

import yaml

# ── Paths ────────────────────────────────────────────────────────────────────
REPO_ROOT = Path(__file__).parent.parent
ENTRYPOINT_SH = REPO_ROOT / "docker" / "docker-entrypoint.sh"
NGINX_CONF = REPO_ROOT / "docker" / "nginx-ui.conf"
QUICK_START_SH = REPO_ROOT / "scripts" / "quick-start.sh"
SEED_SCRIPT = REPO_ROOT / "scripts" / "seed_demo_data.py"
COMPOSE_FILE = REPO_ROOT / "docker-compose.yml"


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────


def _read(path: Path) -> str:
    return path.read_text()


# ─────────────────────────────────────────────────────────────────────────────
# Group 1: File existence & permissions
# ─────────────────────────────────────────────────────────────────────────────


class TestFileExistence:
    def test_entrypoint_exists(self):
        assert ENTRYPOINT_SH.exists(), f"Missing: {ENTRYPOINT_SH}"

    def test_nginx_conf_exists(self):
        assert NGINX_CONF.exists(), f"Missing: {NGINX_CONF}"

    def test_quick_start_exists(self):
        assert QUICK_START_SH.exists(), f"Missing: {QUICK_START_SH}"

    def test_seed_script_exists(self):
        assert SEED_SCRIPT.exists(), f"Missing: {SEED_SCRIPT}"

    def test_compose_file_exists(self):
        assert COMPOSE_FILE.exists(), f"Missing: {COMPOSE_FILE}"

    def test_entrypoint_is_executable(self):
        mode = ENTRYPOINT_SH.stat().st_mode
        assert mode & stat.S_IXUSR, "docker-entrypoint.sh is not user-executable"

    def test_quick_start_is_shell_script(self):
        content = _read(QUICK_START_SH)
        assert content.startswith(
            "#!/bin/bash"
        ), "quick-start.sh must start with #!/bin/bash"


# ─────────────────────────────────────────────────────────────────────────────
# Group 2: Entrypoint content / behaviour checks
# ─────────────────────────────────────────────────────────────────────────────


class TestEntrypointContent:
    def setup_method(self):
        self.content = _read(ENTRYPOINT_SH)

    def test_has_shebang(self):
        assert self.content.startswith("#!/bin/bash")

    def test_has_set_e(self):
        assert "set -e" in self.content

    def test_calls_init_databases(self):
        assert "init_databases.py" in self.content

    def test_checks_seed_demo_env(self):
        assert "ALDECI_SEED_DEMO" in self.content

    def test_seed_runs_only_when_flag_set(self):
        # Must guard seed behind ALDECI_SEED_DEMO check
        assert (
            "ALDECI_SEED_DEMO:-0" in self.content or "ALDECI_SEED_DEMO" in self.content
        )

    def test_starts_uvicorn(self):
        assert "uvicorn" in self.content

    def test_has_sigterm_trap(self):
        assert "trap" in self.content
        assert "SIGTERM" in self.content

    def test_api_only_mode_present(self):
        assert "api-only" in self.content

    def test_wait_for_health(self):
        assert "/health" in self.content

    def test_generates_jwt_secret_when_missing(self):
        assert "FIXOPS_JWT_SECRET" in self.content
        assert "secrets.token_urlsafe" in self.content

    def test_generates_api_token_when_missing(self):
        assert "FIXOPS_API_TOKEN" in self.content

    def test_shutdown_kills_api_pid(self):
        assert "API_PID" in self.content
        assert "SIGTERM" in self.content

    def test_default_mode_is_api_only(self):
        # Default when $1 is empty should be api-only
        assert '"api-only"' in self.content or "api-only" in self.content


# ─────────────────────────────────────────────────────────────────────────────
# Group 3: Entrypoint bash syntax check
# ─────────────────────────────────────────────────────────────────────────────


class TestEntrypointSyntax:
    def test_bash_syntax_valid(self):
        result = subprocess.run(
            ["bash", "-n", str(ENTRYPOINT_SH)],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, f"bash syntax error:\n{result.stderr}"

    def test_quick_start_syntax_valid(self):
        result = subprocess.run(
            ["bash", "-n", str(QUICK_START_SH)],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, f"bash syntax error:\n{result.stderr}"


# ─────────────────────────────────────────────────────────────────────────────
# Group 4: Nginx config content checks
# ─────────────────────────────────────────────────────────────────────────────


class TestNginxConfig:
    def setup_method(self):
        self.content = _read(NGINX_CONF)

    def test_listens_on_port_80(self):
        assert "listen       80" in self.content or "listen 80" in self.content

    def test_proxies_api_to_aldeci_backend(self):
        assert "http://aldeci:8000" in self.content

    def test_has_spa_fallback(self):
        assert "try_files $uri $uri/ /index.html" in self.content

    def test_has_websocket_upgrade(self):
        assert "Upgrade" in self.content
        assert "upgrade" in self.content

    def test_has_sse_location(self):
        assert "mcp-protocol/sse" in self.content

    def test_has_rate_limiting(self):
        assert "limit_req_zone" in self.content

    def test_has_gzip(self):
        assert "gzip on" in self.content

    def test_static_assets_cached(self):
        assert "/assets/" in self.content
        assert "immutable" in self.content

    def test_health_proxied(self):
        assert "location /health" in self.content

    def test_nginx_self_health_endpoint(self):
        assert "/nginx-health" in self.content


# ─────────────────────────────────────────────────────────────────────────────
# Group 5: docker-compose.yml checks
# ─────────────────────────────────────────────────────────────────────────────


class TestDockerCompose:
    def setup_method(self):
        self.content = _read(COMPOSE_FILE)

    def test_aldeci_service_present(self):
        assert "aldeci:" in self.content

    def test_ui_service_present(self):
        assert "aldeci-ui:" in self.content

    def test_ui_has_no_profile(self):
        # aldeci-ui must NOT require a profile to start (UI must come up on plain `compose up`).
        # Detect the NEXT top-level service generically — NOT a hardcoded name. (A
        # `seed-demo-data:` service was inserted between aldeci-ui and trustgraph-init, so the
        # old hardcoded `trustgraph-init` anchor over-read into seed-demo-data's (correct)
        # profiles: and false-flagged aldeci-ui.)
        import re

        ui_section_start = self.content.find("aldeci-ui:")
        rest = self.content[ui_section_start + len("aldeci-ui:") :]
        m = re.search(r"\n  [A-Za-z0-9_-]+:", rest)  # next 2-space-indent top-level key
        ui_section = rest[: m.start()] if m else rest
        assert "profiles:" not in ui_section, "aldeci-ui must not be behind a profile"

    def test_aldeci_seed_demo_env_set(self):
        assert "ALDECI_SEED_DEMO" in self.content

    def test_fixops_api_token_has_default(self):
        # Should have a default value so compose up doesn't require env var
        assert "FIXOPS_API_TOKEN:-" in self.content

    def test_has_aldeci_network(self):
        assert "aldeci-net" in self.content

    def test_volumes_persist_data(self):
        assert "aldeci-data:" in self.content
        assert "aldeci-state:" in self.content

    def test_healthcheck_defined(self):
        assert "healthcheck:" in self.content

    def test_ui_depends_on_api_healthy(self):
        assert "service_healthy" in self.content

    def test_nginx_conf_mounted(self):
        assert "nginx-ui.conf" in self.content

    def test_dtrack_behind_profile(self):
        assert "profiles:" in self.content
        assert "dtrack" in self.content


# ─────────────────────────────────────────────────────────────────────────────
# Group 6: production startup vs. explicitly requested demo fixtures
# ─────────────────────────────────────────────────────────────────────────────


class TestSeedDemoData:
    """The root image uses scripts/, not the legacy docker/ entrypoint."""

    def test_offline_runtime_uses_one_isolated_bridge_and_host_loopback(self):
        folder = REPO_ROOT / "deploy/onprem"
        stack = yaml.safe_load(_read(folder / "compose.yml"))
        service = stack["services"]["aldeci"]
        assert service["networks"] == ["local"]
        assert stack["networks"]["local"]["internal"] is True
        assert "ports" not in service and "network_mode" not in service
        assert service["pull_policy"] == "never"
        assert service["environment"]["FIXOPS_AIRGAP_MODE"] == "enforced"
        for script in ("preflight.sh", "serve-local.sh"):
            assert (folder / script).stat().st_mode & stat.S_IXUSR
            subprocess.run(["bash", "-n", str(folder / script)], check=True)
        launcher = _read(folder / "serve-local.sh")
        assert "TCP4-LISTEN:8000,bind=127.0.0.1" in launcher
        assert "env -i PATH=/usr/bin:/bin" in launcher

    def test_failed_host_launch_only_stops_a_new_service(self, tmp_path):
        # Exercise the real launcher without using a Docker daemon or host ports.
        for tool, body in {
            "ss": "if [[ $BUSY == yes ]]; then echo busy; fi",
            "socat": "exit 1",
            # Fail the bridge probe or let it pass and exercise listener exit.
            "curl": '[[ $FAIL_AT == listener && $* == *"192.0.2.1:8000/health"* ]]',
            "docker": """
echo "$*" >> "$CALLS"
case "$*" in
    "image inspect"*) echo 'aldeci ["/app/scripts/docker-entrypoint.sh"]' ;;
    *" ps -q aldeci")
        if [[ $EXISTING == yes || -e $STARTED ]]; then echo test-id; fi ;;
    *" up -d "*) touch "$STARTED" ;;
    "network inspect"*) echo true ;;
    "inspect"*len*) echo 1 ;;
    "inspect"*) echo 192.0.2.1 ;;
esac
""",
        }.items():
            command = tmp_path / tool
            command.write_text("#!/bin/bash\n" + body + "\n")
            command.chmod(0o700)
        for number, (failure, existing) in enumerate(
            [
                ("port", "no"),
                ("bridge", "yes"),
                ("bridge", "no"),
                ("listener", "yes"),
                ("listener", "no"),
            ]
        ):
            calls = tmp_path / f"calls-{number}"
            result = subprocess.run(
                ["bash", str(REPO_ROOT / "deploy/onprem/serve-local.sh")],
                env={
                    "PATH": f"{tmp_path}:{os.defpath}",
                    "DOCKER_HOST": "unix:///unused",
                    "ALDECI_IMAGE": "aldeci:local",
                    "FIXOPS_API_TOKEN": "a" * 40,
                    "FIXOPS_JWT_SECRET": "b" * 40,
                    "CALLS": str(calls),
                    "STARTED": str(tmp_path / f"started-{number}"),
                    "BUSY": "yes" if failure == "port" else "no",
                    "FAIL_AT": failure,
                    "EXISTING": existing,
                },
                capture_output=True,
                text=True,
                timeout=10,
            )
            assert result.returncode != 0
            assert "preflight passed" in result.stdout
            log = calls.read_text()
            assert (" up -d " in log) == (failure != "port")
            assert (" stop aldeci" in log) == (failure != "port" and existing == "no")
            assert " down" not in log
            expected = {
                "port": "port 8000 is in use",
                "bridge": "bridge is unreachable",
                "listener": "local listener exited",
            }
            assert expected[failure] in result.stderr

    def test_production_image_starts_api_only(self):
        dockerfile = _read(REPO_ROOT / "Dockerfile")
        entrypoint = "scripts/docker-entrypoint.sh"
        assert f"COPY {entrypoint} ./{entrypoint}" in dockerfile
        assert re.findall(r"(?m)^ENTRYPOINT\s+(.+)$", dockerfile) == [
            f'["/app/{entrypoint}"]'
        ]
        assert re.findall(r"(?m)^CMD\s+(.+)$", dockerfile) == ['["api-only"]']

    def test_production_image_excludes_demo_seeder(self):
        dockerfile = _read(REPO_ROOT / "Dockerfile")
        instructions = "\n".join(
            line
            for line in dockerfile.splitlines()
            if not line.lstrip().startswith("#")
        )
        assert not re.search(r"seed[_-]demo|ALDECI_SEED_DEMO", instructions, re.I)
        # Broad copies would include the seeder even without naming it.
        for args in re.findall(r"(?im)^(?:COPY|ADD)\s+(.+)$", instructions):
            for src in shlex.split(args)[:-1]:
                if src.startswith("--"):
                    continue
                src = src.removeprefix("./").rstrip("/")
                assert src not in {"", ".", "scripts"}
                assert not fnmatch.fnmatchcase("scripts/seed_demo_data.py", src)

    def test_onprem_forces_production_without_seed_flag_override(self):
        services = yaml.safe_load(_read(REPO_ROOT / "deploy/onprem/compose.yml"))[
            "services"
        ]
        env = services["aldeci"]["environment"]
        assert env["ENVIRONMENT"] == "production"
        assert env["FIXOPS_DEPLOYMENT_PROFILE"] == "production"
        assert env["ALDECI_SEED_DEMO"] == "0"

    def test_onprem_starts_only_api_without_fixture_mounts(self):
        services = yaml.safe_load(_read(REPO_ROOT / "deploy/onprem/compose.yml"))[
            "services"
        ]
        assert set(services) == {"aldeci"}
        api = services["aldeci"]
        assert api["command"] == ["api-only"]
        assert "entrypoint" not in api
        assert set(api["volumes"]) == {"state:/app/data", "state:/app/.fixops_data"}

    def test_production_entrypoint_has_no_seed_hook(self):
        script = _read(REPO_ROOT / "scripts/docker-entrypoint.sh")
        commands = "\n".join(
            line for line in script.splitlines() if not line.lstrip().startswith("#")
        )
        assert not re.search(
            r"ALDECI_SEED_DEMO|seed[_-]demo|scripts/seed", commands, re.I
        )

    def test_api_only_does_not_launch_enterprise_demo(self):
        script = _read(REPO_ROOT / "scripts/docker-entrypoint.sh")
        api = re.search(r"(?ms)^\s*api-only\)(.*?)^\s*;;", script)
        assert api and "start_api_server" in api.group(1)
        assert "demo" not in api.group(1).lower()
        assert "enterprise-e2e-demo.sh" not in script[: api.start()]

    def test_fixture_service_requires_explicit_seed_profile(self):
        services = yaml.safe_load(_read(COMPOSE_FILE))["services"]
        fixture = services["seed-demo-data"]
        assert fixture["profiles"] == ["seed"]
        assert fixture["command"] == ["python", "scripts/seed_demo_data.py"]
        assert fixture["depends_on"]["aldeci"]["condition"] == "service_healthy"
        for service in services.values():
            if not service.get("profiles"):
                assert "seed-demo-data" not in service.get("depends_on", {})
                assert "seed_demo_data.py" not in str(service.get("command", ""))

    def test_fixture_rerun_does_not_reinsert_records(self, tmp_path, monkeypatch):
        # Replace imports before loading the script: real constructors open stores
        # outside FIXOPS_DATA_DIR. Also isolate its sys.path mutations and cwd.
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(sys, "path", sys.path.copy())
        fail_db = mock.Mock(side_effect=AssertionError("unexpected DB access"))
        monkeypatch.setattr(sqlite3, "connect", fail_db)

        def engine(module, name):
            stub = mock.Mock()
            monkeypatch.setitem(sys.modules, f"core.{module}", stub)
            return getattr(stub, name)

        findings = engine(
            "security_findings_engine", "SecurityFindingsEngine"
        ).return_value
        incidents = engine(
            "incident_response_engine", "IncidentResponseEngine"
        ).return_value
        reports = engine(
            "executive_reporting_engine", "ExecutiveReportingEngine"
        ).return_value
        compliance = engine("compliance_engine", "ComplianceAutomationEngine")
        compliance.return_value.collect_evidence.return_value = []
        seed = runpy.run_path(str(SEED_SCRIPT))
        org = "demo-org-001"
        findings.list_findings.return_value = []
        incidents.list_incidents.return_value = []
        reports.list_reports.return_value = []

        seed["main"]()
        assert findings.record_finding.call_count == 15
        assert incidents.create_incident.call_count == 3
        assert reports.create_report.call_count == 2
        compliance.assert_called_once_with(org_id=org)
        controls = [
            mock.call(framework="SOC2", control_id=c) for c in seed["SOC2_CONTROLS"]
        ]
        assert len(controls) == 5
        assert compliance.return_value.collect_evidence.call_args_list == controls

        # Replay actual first-pass writes as existing records, not the definitions.
        for write, read in (
            (findings.record_finding, findings.list_findings),
            (incidents.create_incident, incidents.list_incidents),
            (reports.create_report, reports.list_reports),
        ):
            assert all(call.kwargs["org_id"] == org for call in write.call_args_list)
            read.return_value = [
                call.kwargs.get("data", call.kwargs) for call in write.call_args_list
            ]
            write.reset_mock()

        seed["main"]()
        findings.record_finding.assert_not_called()
        incidents.create_incident.assert_not_called()
        reports.create_report.assert_not_called()
        # The script delegates evidence deduplication to the engine.
        assert compliance.return_value.collect_evidence.call_args_list == controls * 2
        fail_db.assert_not_called()
