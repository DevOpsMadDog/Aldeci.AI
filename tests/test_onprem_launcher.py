"""First login and isolated restore launcher, without a Docker daemon or sockets."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

LAUNCHER = Path(__file__).resolve().parents[1] / "deploy/onprem/serve-local.sh"
TARGET = "aldeci-restore-run001_state"
CONTAINER = "0123456789abcdef" * 4

DOCKER = """
echo "$*" >> "$CALLS"
case "$*" in
    "image inspect"*) echo 'aldeci ["/app/scripts/docker-entrypoint.sh"]' ;;
    *" config --quiet") ;;
    "volume ls "*) printf '%s\n' "$VOLUMES" ;;
    *" ps -q aldeci") if [[ -f $STARTED ]]; then echo test-id; fi ;;
    *" up -d "*) : > "$STARTED" ;;
    "network inspect"*) echo true ;;
    "inspect"*len*) echo 1 ;;
    "inspect"*) echo 172.19.0.2 ;;
    *" exec -T aldeci python -m core.first_admin 172.19.0.1") exit 42 ;;
    *" stop aldeci") ;;
    *) echo "Unexpected Docker call: $*" >&2; exit 99 ;;
esac
"""


class FirstLoginFailure(unittest.TestCase):
    def launch(
        self,
        *,
        missing=None,
        route="echo '172.19.0.2 dev br-test src 172.19.0.1'",
        volumes="",
    ):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            # Allowlist only local shell utilities. A missing stub must never
            # fall back to a host Docker, network tool or real listener.
            for tool in ("bash", "dirname", "uname", "awk", "env"):
                if tool != missing:
                    (root / tool).symlink_to(shutil.which(tool))
            for name, body in {
                "docker": DOCKER,
                "ss": "exit 0",
                "curl": "exit 0",
                "socat": "exec /bin/sleep 5",
                "ip": route,
            }.items():
                if name != missing:
                    stub = root / name
                    stub.write_text("#!/bin/bash\n" + body + "\n")
                    stub.chmod(0o700)
            calls = root / "calls"
            calls.touch()
            result = subprocess.run(
                [str(LAUNCHER), "--first-login"],
                env={
                    "PATH": temp,
                    "DOCKER_HOST": "unix:///unused",
                    "ALDECI_IMAGE": "aldeci:local",
                    "FIXOPS_API_TOKEN": "a" * 40,
                    "FIXOPS_JWT_SECRET": "b" * 40,
                    "CALLS": str(calls),
                    "STARTED": str(root / "started"),
                    "VOLUMES": volumes,
                },
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertNotIn("ALDECI is ready", result.stdout)
            return result, calls.read_text()

    def test_missing_tool_does_not_create_volume(self):
        for tool in ("ip", "awk"):
            with self.subTest(tool=tool):
                result, calls = self.launch(missing=tool)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(f"requires {tool}", result.stderr)
                self.assertNotIn(" up ", calls)
                self.assertNotIn(" stop ", calls)

    def test_retained_volume_prevents_rearming(self):
        result, calls = self.launch(volumes="one\naldeci-onprem_state\nother")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("requires a new installation", result.stderr)
        self.assertNotIn(" up ", calls)

    def test_provision_failure_stops_new_service_but_keeps_volume(self):
        result, calls = self.launch()
        self.assertEqual(result.returncode, 42, result.stderr)
        self.assertIn("core.first_admin 172.19.0.1", calls)
        self.assertEqual(calls.count(" stop aldeci"), 1)
        self.assertLess(calls.index(" up -d "), calls.index(" stop aldeci"))
        self.assertNotIn(" down", calls)
        self.assertNotIn("volume rm", calls)
        self.assertIn("without --first-login", result.stderr)

    def test_missing_route_source_stops_before_provisioning(self):
        result, calls = self.launch(route="echo '172.19.0.2 dev br-test'")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("bridge source address", result.stderr)
        self.assertNotIn("core.first_admin", calls)
        self.assertIn(" stop aldeci", calls)


RESTORE_DOCKER = r"""
set -eu
base=${0%/*}
if [[ $1 == --host=* ]]; then
    # Exercise the launcher's actual marker reader in a disposable volume directory.
    [[ $1 == --host=unix:///var/run/docker.sock && $2 == --config && -d $3 && $4 == run ]]
    [[ ! -v FIXOPS_API_TOKEN && ! -v FIXOPS_JWT_SECRET ]]
    [[ $* == *"--network=none"* && $* == *"--read-only"* && $* == *"--pull=never"* ]]
    [[ $* == *"--user=0:0"* && $* == *"--entrypoint=/usr/local/bin/python3"* ]]
    [[ $* == *"type=volume,src=aldeci-restore-run001_state,dst=/state,volume-nocopy,readonly"* ]]
    [[ $* != *"aldeci-onprem_state"* ]]
    echo marker >> "$base/calls"
    cd "$base/state"
    exec python3 "${@: -5}"
fi
echo "$*" >> "$base/calls"
[[ $DOCKER_HOST == unix:///var/run/docker.sock ]]
[[ $ALDECI_RESTORE_VOLUME == aldeci-restore-run001_state ]]
case "$*" in
    "image inspect"*".Config.User"*) echo 'aldeci ["/app/scripts/docker-entrypoint.sh"]' ;;
    "image inspect"*".Id"*) echo "$IMAGE" ;;
    *" config --quiet") ;;
    *" config --format json") /bin/cat "$base/config" ;;
    *" ps -q aldeci")
        if [[ -f $base/up || $SCENARIO == existing ]]; then
            if [[ $SCENARIO == full ]]; then echo "$CID"; else echo "${CID:0:12}"; fi
        fi ;;
    "inspect --type container --format {{.Id}} "*)
        case $SCENARIO in
            lookup) exit 1 ;;
            truncated) echo "${CID:0:12}" ;;
            unrelated) echo "f${CID:1}" ;;
            ambiguous) echo "$CID"; echo "$CID" ;;
            *) echo "$CID" ;;
        esac ;;
    "ps "*"volume=aldeci-onprem_state") if [[ $SCENARIO == original ]]; then echo source; fi ;;
    "ps "*"project=aldeci-onprem") if [[ $SCENARIO == project ]]; then echo busy; fi ;;
    "ps "*"volume=aldeci-restore-run001_state")
        if [[ $SCENARIO == writer ]]; then echo busy; fi
        if [[ -f $base/up ]]; then
            echo "$CID"
            if [[ $SCENARIO == concurrent ]]; then echo more; fi
        fi ;;
    "volume inspect"*"org.aldeci.restore"*"aldeci-restore-run001_state")
        if [[ $SCENARIO == label ]]; then echo 'local null none'
        elif [[ $SCENARIO == driver ]]; then echo "custom null $NONCE"
        else echo "local null $NONCE"; fi ;;
    *" up -d "*) : > "$base/up" ;;
    "inspect "*".HostConfig"*)
        if [[ $SCENARIO == published ]]; then echo published
        else echo "$IMAGE aldeci-restore-run001 private"; fi ;;
    "inspect "*".Mounts"*)
        echo "volume $ALDECI_RESTORE_VOLUME /app/.fixops_data true"
        case $SCENARIO in
            mounts) echo "volume aldeci-onprem_state /app/data true" ;;
            alias) echo "volume $ALDECI_RESTORE_VOLUME /app/wrong true" ;;
            *) echo "volume $ALDECI_RESTORE_VOLUME /app/data true" ;;
        esac ;;
    "network inspect"*"aldeci-restore-run001_local")
        if [[ $SCENARIO == external ]]; then echo false; else echo true; fi ;;
    "inspect"*len*) if [[ $SCENARIO == networks ]]; then echo 2; else echo 1; fi ;;
    "inspect"*"aldeci-restore-run001_local"*) echo 172.19.0.2 ;;
    *" stop aldeci") ;;
    *) exit 99 ;;
esac
"""


class RestoredLaunch(unittest.TestCase):
    def launch(self, scenario="", target=TARGET, **overrides):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for tool in ("bash", "env", "dirname", "uname", "mktemp", "rmdir"):
                (root / tool).symlink_to(shutil.which(tool))
            (root / "python3").symlink_to(sys.executable)
            for name, body in {
                "docker": RESTORE_DOCKER,
                "ss": "exit 0",
                "curl": 'echo "curl $*" >> "${0%/*}/calls"',
                "socat": 'echo "listener $*" >> "${0%/*}/calls"; exec /bin/sleep 0.1',
            }.items():
                stub = root / name
                stub.write_text("#!/bin/bash\n" + body + "\n")
                stub.chmod(0o700)
            calls = root / "calls"
            calls.touch()
            state = root / "state"
            state.mkdir()
            nonce = "a1" * 16
            if scenario != "empty":
                (state / "users.db").touch()
            marker = state / ".aldeci-restore-complete"
            if scenario == "symlink":
                (state / "other").write_text(nonce)
                (state / "other").chmod(0o600)
                marker.symlink_to("other")
            elif scenario != "missing":
                marker.write_text("b" * 32 if scenario == "mismatch" else nonce)
                marker.chmod(0o600)
            config = {
                "name": "aldeci-restore-run001",
                "volumes": {
                    "state": {
                        "name": (
                            "aldeci-onprem_state" if scenario == "overlay" else TARGET
                        ),
                        "external": True,
                    }
                },
                "services": {
                    "aldeci": {
                        "image": "aldeci:offline",
                        "environment": {"TEST": "confidential-value"},
                        "volumes": [
                            {"type": "volume", "source": "state", "target": path}
                            for path in ("/app/data", "/app/.fixops_data")
                        ],
                    }
                },
            }
            (root / "config").write_text(json.dumps(config))
            result = subprocess.run(
                [str(LAUNCHER), "--restore", target],
                env={
                    "PATH": tmp,
                    "ALDECI_RESTORE_VOLUME": "aldeci-onprem_state",
                    "ALDECI_IMAGE": "aldeci:offline",
                    "FIXOPS_API_TOKEN": "t" * 40,
                    "FIXOPS_JWT_SECRET": "s" * 40,
                    "IMAGE": "sha256:" + "f" * 64,
                    "CID": CONTAINER,
                    "NONCE": nonce,
                    "SCENARIO": scenario,
                    **overrides,
                },
                capture_output=True,
                text=True,
                timeout=10,
            )
            trace = calls.read_text()
            for secret in (nonce, "t" * 40, "s" * 40, "confidential-value"):
                self.assertNotIn(secret, result.stdout + result.stderr + trace)
            self.assertNotIn("first_admin", trace)
            self.assertNotIn("volume rm", trace)
            self.assertNotIn("-p aldeci-onprem ", trace)
            return result, trace

    def test_new_project_serves_only_the_restored_volume(self):
        result, trace = self.launch()
        self.assertEqual(result.returncode, 0, result.stderr + trace)
        self.assertIn("ALDECI is ready", result.stdout)
        self.assertIn(
            "-p aldeci-restore-run001 -f compose.yml -f restore.compose.yml up", trace
        )
        self.assertLess(trace.index("marker"), trace.index(" up "))
        self.assertIn(
            "inspect --type container --format {{.Id}} " + CONTAINER[:12] + "\n", trace
        )
        self.assertIn("{{end}} " + CONTAINER + "\n", trace)
        self.assertIn("listener TCP4-LISTEN:8000,bind=127.0.0.1", trace)
        self.assertIn("TCP4:172.19.0.2:8000", trace)
        self.assertNotIn(" stop ", trace)

    def test_full_compose_id_is_also_accepted(self):
        result, trace = self.launch("full")
        self.assertEqual(result.returncode, 0, result.stderr + trace)
        self.assertIn(
            "inspect --type container --format {{.Id}} " + CONTAINER + "\n", trace
        )
        self.assertIn("ALDECI is ready", result.stdout)

    def test_invalid_project_and_remote_engine_never_contact_docker(self):
        for override in (
            {"target": "aldeci-onprem_state"},
            {"target": "aldeci-restore-Mixed_state"},
            {"target": "aldeci-restore-" + "x" * 41 + "_state"},
            {"DOCKER_HOST": "tcp://remote:2375"},
            {"DOCKER_CONTEXT": "remote"},
            {"ALDECI_IMAGE": ""},
        ):
            with self.subTest(override=override):
                result, trace = self.launch(**override)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(trace)

    def test_prelaunch_failures_do_not_start_or_stop_services(self):
        for scenario in (
            "original",
            "project",
            "writer",
            "existing",
            "driver",
            "label",
            "overlay",
            "missing",
            "empty",
            "mismatch",
            "symlink",
        ):
            with self.subTest(scenario=scenario):
                result, trace = self.launch(scenario)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn(" up ", trace)
                self.assertNotIn(" stop ", trace)
                self.assertNotIn("listener", trace)
                if scenario in ("missing", "empty", "mismatch", "symlink"):
                    self.assertIn("completion marker", result.stderr)

    def test_wrong_runtime_stops_new_service_before_connecting(self):
        for scenario in (
            "lookup",
            "truncated",
            "unrelated",
            "ambiguous",
            "mounts",
            "alias",
            "external",
            "networks",
            "concurrent",
            "published",
        ):
            with self.subTest(scenario=scenario):
                result, trace = self.launch(scenario)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(trace.count(" up -d "), 1)
                self.assertEqual(trace.count(" stop aldeci"), 1)
                self.assertLess(trace.index(" up -d "), trace.index(" stop aldeci"))
                self.assertNotIn("curl ", trace)
                self.assertNotIn("listener", trace)


if __name__ == "__main__":
    unittest.main()
