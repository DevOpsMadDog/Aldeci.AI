"""First-login launcher failure paths, without a Docker daemon or sockets."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

LAUNCHER = Path(__file__).resolve().parents[1] / "deploy/onprem/serve-local.sh"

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
        self.assertNotIn(" down", calls)
        self.assertNotIn("volume rm", calls)
        self.assertIn("without --first-login", result.stderr)

    def test_missing_route_source_stops_before_provisioning(self):
        result, calls = self.launch(route="echo '172.19.0.2 dev br-test'")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("bridge source address", result.stderr)
        self.assertNotIn("core.first_admin", calls)
        self.assertIn(" stop aldeci", calls)


if __name__ == "__main__":
    unittest.main()
