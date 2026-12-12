"""Standalone health report tests. No Docker daemon or sockets required."""

import importlib.util
import io
import json
import subprocess
import unittest
from contextlib import redirect_stderr, redirect_stdout
from email.message import Message
from pathlib import Path
from unittest.mock import MagicMock, call, patch

SCRIPT = Path(__file__).resolve().parents[1] / "deploy/onprem/health_report.py"
SPEC = importlib.util.spec_from_file_location("health_report", SCRIPT)
report = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(report)

CONTAINER = "abcd" * 16
HEALTH = b'{"status":"healthy","service":"aldeci-api","other":"private details"}'
SHELL = b'<title>ALDECI | Console</title><div id="root"></div>'
KEYS = {
    "app_live",
    "ui_shell",
    "single_service",
    "state_mounted",
    "internal_network",
    "unpublished_ports",
}
ENGINE = KEYS - {"app_live", "ui_shell"}


def endpoint(body, media_type, status=200):
    conn = MagicMock()
    response = conn.getresponse.return_value.__enter__.return_value
    response.status = status
    response.headers = Message()
    response.headers["Content-Type"] = media_type + "; charset=utf-8"
    response.read.return_value = body
    return conn


class HealthReportTest(unittest.TestCase):
    def run_report(
        self,
        *,
        container=CONTAINER,
        flags="true true true true",
        internal="true",
        api=None,
        ui=None,
        failed=(),
    ):
        def run(command, **kwargs):
            self.assertEqual(
                command[:3], ["docker", "--host", "unix:///var/run/docker.sock"]
            )
            self.assertEqual(set(kwargs["env"]), {"PATH"})
            self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)
            self.assertTrue(kwargs["check"])
            self.assertEqual(kwargs["timeout"], 5)
            if command[3] == "ps":
                self.assertIn("label=com.docker.compose.project=aldeci-onprem", command)
                self.assertIn("status=running", command)
                value = container
            elif command[3] == "container":
                self.assertEqual(command[4:6], ["inspect", "--format"])
                self.assertEqual(command[-1], CONTAINER)
                self.assertNotIn(".Env", command[6])
                value = flags
            else:
                self.assertEqual(
                    command[3:],
                    [
                        "network",
                        "inspect",
                        "--format",
                        "{{.Internal}}",
                        "aldeci-onprem_local",
                    ],
                )
                value = internal
            if isinstance(value, Exception):
                raise value
            return subprocess.CompletedProcess(command, 0, stdout=value + "\n")

        api = api or endpoint(HEALTH, "application/json")
        ui = ui or endpoint(SHELL, "text/html")
        stdout = io.StringIO()
        stderr = io.StringIO()
        with (
            patch.object(report.sys, "argv", [str(SCRIPT)]),
            patch.object(report.subprocess, "run", side_effect=run),
            patch.object(report, "HTTPConnection", side_effect=[api, ui]) as connect,
            redirect_stdout(stdout),
            redirect_stderr(stderr),
        ):
            status = report.main()
        self.assertEqual(
            connect.call_args_list, [call("127.0.0.1", 8000, timeout=5)] * 2
        )
        for conn, path in ((api, "/health"), (ui, "/")):
            conn.request.assert_called_once_with("GET", path)
            conn.close.assert_called_once_with()
        self.assertEqual(stderr.getvalue(), "")
        expected = {key: key not in failed for key in KEYS}
        self.assertEqual(stdout.getvalue(), json.dumps(expected, sort_keys=True) + "\n")
        self.assertEqual(status, int(bool(failed)))

    def test_healthy_and_only_allowlisted_booleans(self):
        self.run_report()

    def test_absent_ambiguous_or_wrong_service(self):
        for container in ("", CONTAINER + "\n" + "b" * 64, "unexpected details"):
            with self.subTest(container=container):
                self.run_report(container=container, failed=ENGINE)
        for flags in ("false true true true", "unexpected details"):
            self.run_report(flags=flags, failed=ENGINE)

    def test_misconfigured_mount_network_and_ports(self):
        self.run_report(flags="true true true false", failed={"state_mounted"})
        self.run_report(flags="true true false true", failed={"unpublished_ports"})
        self.run_report(flags="true false true true", failed={"internal_network"})
        self.run_report(internal="false", failed={"internal_network"})

    def test_engine_errors_never_printed(self):
        self.run_report(container=FileNotFoundError("private details"), failed=ENGINE)
        self.run_report(
            flags=subprocess.TimeoutExpired("private details", 5), failed=ENGINE
        )
        self.run_report(
            internal=subprocess.CalledProcessError(1, "private details"),
            failed={"internal_network"},
        )

    def test_wrong_or_oversized_payloads(self):
        for body in (
            b"not JSON",
            b"[]",
            b'{"status":"healthy","service":"other"}',
            b'{"status":"starting","service":"aldeci-api"}',
            HEALTH + b" " * report.BODY_LIMIT,
        ):
            self.run_report(api=endpoint(body, "application/json"), failed={"app_live"})
        self.run_report(
            ui=endpoint(b"private details", "text/html"), failed={"ui_shell"}
        )
        self.run_report(ui=endpoint(SHELL, "text/plain"), failed={"ui_shell"})

    def test_no_redirect_or_retry_on_timeout(self):
        api = endpoint(HEALTH, "application/json", 302)
        ui = endpoint(SHELL, "text/html")
        ui.getresponse.side_effect = TimeoutError("private details")
        self.run_report(api=api, ui=ui, failed={"app_live", "ui_shell"})
        api.getresponse.return_value.__enter__.return_value.read.assert_not_called()

    def test_does_not_accept_destinations_or_echo_arguments(self):
        with (
            patch.object(report.sys, "argv", [str(SCRIPT), "private details"]),
            patch.object(report, "engine_checks") as engine,
            patch.object(report, "HTTPConnection") as connect,
            redirect_stdout(io.StringIO()) as out,
            redirect_stderr(io.StringIO()) as err,
        ):
            self.assertEqual(report.main(), 2)
        engine.assert_not_called()
        connect.assert_not_called()
        self.assertEqual(out.getvalue() + err.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
