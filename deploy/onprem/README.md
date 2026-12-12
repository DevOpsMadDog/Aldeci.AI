# ALDECI on one offline host

Use the production image built from the repository's **root Dockerfile**.
It contains the React UI and API. Its `api-only` command serves both on one
origin. Do not use the separate API image or a UI build targeting a hosted
API. The runtime needs no image registry, hosted database or cloud model.

## Prepare the host

Use native Linux with a local Docker Engine and a host-reachable private bridge,
Docker Compose v2 supporting `pull_policy: never` and `up --wait`, Bash, curl,
iproute2 (`ss` and `ip`), awk and the site-approved socat package.
Reserve host port 8000.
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
See [SQLite recovery](RECOVERY.md) for a one-database rehearsal; it is not
a substitute for a complete service restore.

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
