"""Read-only local ALDECI checks. Emit only a fixed set of booleans."""

import json
import os
import re
import signal
import subprocess
import sys
import time
from contextlib import contextmanager
from http.client import HTTPConnection, HTTPException

TIMEOUT = 5
BODY_LIMIT = 65536
RESTORE_VOLUME = re.compile(r"aldeci-restore-[a-z0-9][a-z0-9-]{0,39}_state")

# Ask Docker for flags only, not full inspection records. Check both configured
# and active port mappings: the exposed, unbound 8000/tcp entry is normal.
CONTAINER_FLAGS = """
{{- $service := index .Config.Labels "com.docker.compose.service" -}}
{{- $running := and .State.Running (eq $service "aldeci") -}}
{{- $networks := .NetworkSettings.Networks -}}
{{- $private := and (eq (len $networks) 1) (index $networks "@PROJECT@_local") -}}
{{- $unpublished := not (or .HostConfig.PublishAllPorts .HostConfig.PortBindings) -}}
{{- range .NetworkSettings.Ports -}}
  {{- if . }}{{ $unpublished = false }}{{ end -}}
{{- end -}}
{{- $data := false -}}
{{- $alias := false -}}
{{- range .Mounts -}}
  {{- if and (eq .Type "volume") (eq .Name "@PROJECT@_state") .RW -}}
    {{- if eq .Destination "/app/data" }}{{ $data = true }}{{ end -}}
    {{- if eq .Destination "/app/.fixops_data" }}{{ $alias = true }}{{ end -}}
  {{- end -}}
{{- end -}}
{{ $running }} {{ if $private }}true{{ else }}false{{ end }} {{ $unpublished }} {{ and $data $alias }}
"""


def docker(*args):
    """Ignore remote contexts, credentials and proxy settings in the shell."""
    try:
        return subprocess.run(
            ["docker", "--host", "unix:///var/run/docker.sock", *args],
            env={"PATH": os.environ.get("PATH", os.defpath)},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=TIMEOUT,
            check=True,
            text=True,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return ""


def engine_checks(project):
    checks = {
        "single_service": False,
        "internal_network": False,
        "unpublished_ports": False,
        "state_mounted": False,
    }
    container = docker(
        "ps",
        "--quiet",
        "--no-trunc",
        "--filter",
        "status=running",
        "--filter",
        f"label=com.docker.compose.project={project}",
    )
    # A second container (even for a different service) makes this ambiguous.
    if not re.fullmatch("[0-9a-f]{64}", container):
        return checks
    # Only the fixed project or a validated restore prefix can reach this slot.
    template = CONTAINER_FLAGS.replace("@PROJECT@", project)
    flags = docker("container", "inspect", "--format", template, container)
    if not re.fullmatch(r"true( (true|false)){3}", flags):
        return checks
    _, private, unpublished, mounted = flags.split()
    checks["single_service"] = True
    checks["unpublished_ports"] = unpublished == "true"
    checks["state_mounted"] = mounted == "true"
    checks["internal_network"] = (
        private == "true"
        and docker(
            "network", "inspect", "--format", "{{.Internal}}", f"{project}_local"
        )
        == "true"
    )
    return checks


@contextmanager
def request_deadline():
    """Bound the entire request, not just individual socket waits.

    This standalone Linux CLI runs on the main thread. A real-time alarm
    also interrupts http.client while it is reading headers or chunk framing.
    """

    def expired(signum, frame):
        raise TimeoutError

    previous = signal.signal(signal.SIGALRM, expired)
    started = time.monotonic()
    remaining, interval = signal.setitimer(signal.ITIMER_REAL, TIMEOUT)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)
        if remaining:
            remaining -= time.monotonic() - started
            signal.setitimer(signal.ITIMER_REAL, max(remaining, 0.000001), interval)


def fetch(path, media_type):
    # HTTPConnection makes a direct request and never follows redirects.
    connection = HTTPConnection("127.0.0.1", 8000, timeout=TIMEOUT)
    try:
        with request_deadline():
            connection.request("GET", path)
            with connection.getresponse() as response:
                if (
                    response.status != 200
                    or response.headers.get_content_type() != media_type
                ):
                    return b""
                body = response.read(BODY_LIMIT + 1)
                return body if len(body) <= BODY_LIMIT else b""
    except (OSError, HTTPException, ValueError):
        return b""
    finally:
        connection.close()


def app_live():
    try:
        health = json.loads(fetch("/health", "application/json"))
    except (ValueError, RecursionError):
        return False
    return (
        isinstance(health, dict)
        and health.get("status") == "healthy"
        and health.get("service") == "aldeci-api"
    )


def main():
    args = sys.argv[1:]
    if not args:
        project = "aldeci-onprem"
    elif (
        len(args) == 2 and args[0] == "--restore" and RESTORE_VOLUME.fullmatch(args[1])
    ):
        project = args[1].removesuffix("_state")
    else:
        return 2
    checks = engine_checks(project)
    checks["app_live"] = app_live()
    html = fetch("/", "text/html")
    checks["ui_shell"] = b'id="root"' in html and b"<title>ALDECI" in html
    print(json.dumps(checks, sort_keys=True))
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
