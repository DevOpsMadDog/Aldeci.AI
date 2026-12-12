# ALDECI on one offline host

Use the production image built from the repository's **root Dockerfile**.
It contains the React UI and API. Its `api-only` command serves both on one
origin. Do not use the separate API image or a UI build targeting a hosted
API. The runtime needs no image registry, hosted database or cloud model.

## Prepare the host

Use native Linux with a local Docker Engine and a host-reachable private bridge,
Docker Compose v2 supporting `pull_policy: never` and `up --wait`, Bash, curl,
iproute2 (`ss` and `ip`), awk and the site-approved socat package.
Reserve host port 8000. The diagnostic and recovery utilities need host
Python 3.11.4 or newer and a local Docker Engine at the default Unix socket.
Docker Desktop and rootless setups without host bridge access are not supported.
Transfer this directory and an approved image archive for the host architecture
through your offline release process. Verify the archive against the release
manifest before loading it. Set `ALDECI_IMAGE_ARCHIVE` to the verified local
archive path. If the image is already loaded, skip this command:

```sh
docker image load -i "$ALDECI_IMAGE_ARCHIVE"
```

For a bundled release, follow the [offline package procedure](PACKAGE.md)
first. The outer release tar is not a Docker image. Verify and unpack it,
then load the inner `image.tar`.

Export these variables to the operator shell using your local secrets manager
or service manager. Keep the variables available for all Compose commands.

| Variable | Required value |
| --- | --- |
| `ALDECI_IMAGE` | Exact local image reference from the approved release, preferably a versioned tag. |
| `FIXOPS_API_TOKEN` | Random API credential, at least 32 characters without whitespace. |
| `FIXOPS_JWT_SECRET` | Independent random signing secret, at least 32 characters without whitespace. Retain it across restarts. |

Do not commit credentials, put them in shell history, or share rendered
Compose configuration. Docker administrators can inspect container environment
variables. The commands below ignore implicit `.env` files.

## Optional first login on a new, dedicated host

For an empty installation only, use `./serve-local.sh --first-login` **instead of**
the ordinary first start. Keep the operator shell and the local browser on a
trusted single-user Linux host. The launcher checks for an existing service or
named volume and will not arm setup on either. Wait for the ready message, then
open [the local Console](http://127.0.0.1:8000/) on that host, not via a proxy.
Choose Password, enter username `admin` and setup password `admin`, then choose
a new, unique password (at least 12 characters, at most 72 UTF-8 bytes).

No session or account is created with the setup password alone. The window
expires after ten minutes or an API restart and cannot be reopened by the
launcher on that volume. After completion, use `admin` and the replacement
password. If setup expires, use the independently managed API credential and
the site's normal account provisioning process. Never delete data to rearm
setup. Keep this option disabled on multi-user or remotely accessible hosts:
anyone with access to the local listener during setup could claim the account.
For a shared enterprise installation, provision individual identities instead.
No hosted page, preview or existing account is changed by this option.

## Start and verify

Run from this directory with the three variables exported and no conflicting
Compose project overrides. Run the launcher in the foreground under a local
service supervisor or in its own terminal:

```sh
./serve-local.sh
```

The launcher runs preflight, starts the preloaded image, confirms that there
is exactly one internal network and checks the host-to-container health path.
It then starts a foreground loopback-only listener, without inheriting the
operator credentials. In another terminal, verify the browser-facing path:

```sh
curl -fsS http://127.0.0.1:8000/health
```

Stop if preflight fails. It checks settings, the Docker endpoint, Compose
syntax and local image metadata without starting containers. It does not
verify image provenance, UI contents, port availability or disk capacity.
Allow up to 270 seconds for Compose startup, plus the listener check.
If the launch fails before the listener is ready, the launcher attempts to
stop a service it started, never a previously running one. Check its status
before retrying; the data volume is retained. Expect `status: healthy` and
`service: aldeci-api` in the JSON response. This is a liveness check, not a
data integrity or feature test. Open [Aldeci](http://127.0.0.1:8000/) on
the same host to confirm that the UI loads. The container does not publish
ports: the host listener connects to its private bridge address. If the host
cannot connect, check local bridge routing and the host firewall. Do not add
an outbound network to work around a failed check.

## Data and limits

See [Metadata quality](METADATA.md) to provision separate named roles,
[record a current observation](METADATA.md#first-record-and-handoff-check)
and exercise an independent approval. The startup credential alone cannot
approve a rule. An empty inventory is not an accepted handoff.
Use the [handoff gate](HANDOFF.md) for an aggregate decision in a downstream
workflow. A ready result means the selected metadata checks passed, not that
the underlying software is safe to release.
Follow [full-volume recovery](RECOVERY.md) for the complete stopped data
volume. The separate single-database procedure cannot recover an installation.

## Commission a site

From the verified kit, run `python3 health_report.py` after normal startup.
It returns six booleans covering API liveness, UI shell, one running project
service, one internal network, unpublished ports and both data mounts. Exit
0 requires all six; 1 means one or more failed. No logs, identifiers or
credentials are included. This is not an application transaction, data check,
inspection of host routing or outbound traffic measurement.

Set `APPROVED_SHA256` to the independently approved **outer release tar**
digest, not the GitHub ZIP, image or data backup. Set `SITE_DIR` to a
private, empty, local evidence directory. Start with a blank site record:

```sh
umask 077
(set -C; python3 site_acceptance.py init --sha256 "$APPROVED_SHA256" > "$SITE_DIR/site.json")
python3 site_acceptance.py check "$SITE_DIR/site.json" --sha256 "$APPROVED_SHA256"
```

Expect 11 pending checks and exit 1, not a pass. Keep the original fields
and criteria. For each completed item enter `status` (`pass` or `fail`),
`owner` (local ID, 2 to 48 letters, digits, periods, hyphens or underscores,
alphanumeric first, not `unknown`, `unassigned`, `pending`, `tbd` or `none`
in any case), `date` (YYYY-MM-DD, not in the future) and a unique
`evidence_ref` (`EV-` followed by 4 to 12 digits) from the local register.
Do not put credentials, evidence payloads or customer records in this file.
Re-run check after each decision. Exit 1 means incomplete or failed, 2 means
invalid input, and 0 means all attestations are recorded as passes. This
does not authenticate people, read evidence, verify the installation, or
authorize production. Retain the signed site decisions separately.
Assign a site release custodian for the form and journal and agree on
retention before starting. Limit access to named operators. The journal stores
timing and pass/fail values, not the diagnostic response; the form contains
owner IDs and register references. Neither substitutes for the source evidence.

### Record continuous health

Run under a local supervisor in the foreground during the agreed workload.
Do not restart the recorder into an existing journal.

```sh
python3 soak.py record "$SITE_DIR/health.jsonl" --sha256 "$APPROVED_SHA256" --hours 72 --interval 60
python3 soak.py check "$SITE_DIR/health.jsonl" --sha256 "$APPROVED_SHA256"
```

A 72-hour run requires 4,321 consecutive passing reports including both
endpoints. A failed report, clock discontinuity or missed interval beyond
the two-second tolerance stops recording. Retain the failed file and start a
new run after investigation. `check` returns 0 only for a complete journal
covering at least 72 hours at 60-second intervals; failed or incomplete runs
return 1 and malformed input or a mismatched digest returns 2. A short
successful recording is not a qualifying check. The checksum is not a
signature; the release digest is supplied by the operator. Keep independent
records for image identity, actual workload, latency, restarts, memory,
database errors and outbound traffic. No workload generator is run here.

## Shutdown and limitations

The local Compose volume `aldeci-onprem_state` backs `/app/data` and its
legacy alias `/app/.fixops_data`. Keep the same Compose project name on
restart. Stop the foreground listener first (Ctrl+C or stop its supervisor);
it does not stop the container. Then, with the same operator environment:

```sh
docker compose --env-file /dev/null -p aldeci-onprem -f compose.yml down
```

Restart the launcher after any container or network replacement so it uses
the current private address. Never leave a listener running across replacement.
Do not use `down -v` or prune the volume. Back up the entire stopped volume
with ownership preserved, and protect the credentials separately. Test restores
with the matching image and credentials before upgrading. Files outside those
mounts are not durable.

This is a single-worker, local SQLite deployment, not HA. The host listener is
loopback-only HTTP. Limit bridge access to the trusted host, do not attach
other services, and do not enable IP forwarding to this bridge from the LAN.
The container uses one internal bridge, enforced offline
mode, disabled telemetry and no demo seeder. No live feeds, hosted integrations,
model downloads or automatic updates are provided. Supply offline assets and
replacement images through your site process. The Compose network does not
isolate the host or browser and does not certify a physical air gap.
