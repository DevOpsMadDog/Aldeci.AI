# ALDECI on one offline host

Use the production image built from the repository's **root Dockerfile**.
It contains the React UI and API. Its `api-only` command serves both on one
origin. Do not use the separate API image or a UI build targeting a hosted
API. The runtime needs no image registry, hosted database or cloud model.

## Prepare the host

Use Linux with a local Docker Engine, Docker Compose v2 supporting
`pull_policy: never` and `up --wait`, Bash and curl. Reserve host port 8000.
Transfer this directory and an approved image archive for the host architecture
through your offline release process. Verify the archive against the release
manifest before loading it. If the image is already loaded, skip this command:

```sh
docker image load -i "$ALDECI_IMAGE_ARCHIVE"
```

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

## Start and verify

Run from this directory in a shell with the three variables exported:

```sh
./preflight.sh
docker compose --env-file /dev/null -f compose.yml up -d --no-build --pull never --wait --wait-timeout 270
docker compose --env-file /dev/null -f compose.yml ps
curl -fsS http://127.0.0.1:8000/health
```

Stop if preflight fails. It checks settings, the Docker endpoint, Compose
syntax and local image metadata without starting containers. It does not
verify image provenance, UI contents, port availability or disk capacity.
Allow up to three minutes for cold startup. Expect `status: healthy` and
`service: aldeci-api` in the JSON response. This is a liveness check, not a
data integrity or feature test. Open [Aldeci](http://127.0.0.1:8000/) on
the same host to confirm that the UI loads. If the host cannot connect,
check the local Engine's support for publishing ports on internal bridges.
Do not add an outbound network to work around a failed check.

## Data and limits

See [Metadata quality](METADATA.md) to provision separate named roles and
exercise a proposal. The startup credential alone cannot approve a rule.
See [SQLite recovery](RECOVERY.md) for a one-database rehearsal; it is not
a substitute for a complete service restore.

The local Compose volume `aldeci-onprem_state` backs `/app/data` and its
legacy alias `/app/.fixops_data`. Keep the same Compose project name on
restart. To stop before backing up or upgrading:

```sh
docker compose --env-file /dev/null -f compose.yml down
```

Do not use `down -v` or prune the volume. Back up the entire stopped volume
with ownership preserved, and protect the credentials separately. Test restores
with the matching image and credentials before upgrading. Files outside those
mounts are not durable.

This is a single-worker, local SQLite deployment, not HA. Port 8000 is
loopback-only HTTP. The container uses one internal bridge, enforced offline
mode, disabled telemetry and no demo seeder. No live feeds, hosted integrations,
model downloads or automatic updates are provided. Supply offline assets and
replacement images through your site process. The Compose network does not
isolate the host or browser and does not certify a physical air gap.
