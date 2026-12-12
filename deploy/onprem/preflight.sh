#!/usr/bin/env bash
# Validate the local prerequisites only. Do not print rendered environment values.
set -euo pipefail

fail() {
    printf 'Aldeci preflight: %s\n' "$1" >&2
    exit 1
}

cd -- "$(dirname -- "$0")"
[[ -n ${ALDECI_IMAGE:-} && $ALDECI_IMAGE != -* ]] ||
    fail 'Set ALDECI_IMAGE to the preloaded production image reference.'
for key in FIXOPS_API_TOKEN FIXOPS_JWT_SECRET; do
    value=${!key:-}
    [[ ${#value} -ge 32 && $value != *[[:space:]]* ]] ||
        fail "$key must contain at least 32 characters and no whitespace."
done
[[ $FIXOPS_API_TOKEN != "$FIXOPS_JWT_SECRET" ]] ||
    fail 'Supply different values for FIXOPS_API_TOKEN and FIXOPS_JWT_SECRET.'

command -v docker >/dev/null || fail 'Install Docker Engine and the Compose plugin.'
command -v socat >/dev/null || fail 'Install the site-approved socat package for the local listener.'
command -v curl >/dev/null || fail 'Install curl for local health checks.'
command -v ss >/dev/null || fail 'Install iproute2 for the host listener check.'
[[ $(uname -s) == Linux ]] || fail 'Use a native Linux host with local bridge access.'
endpoint=${DOCKER_HOST:-}
if [[ -n ${DOCKER_CONTEXT:-} || -z $endpoint ]]; then
    endpoint=$(docker context inspect --format '{{.Endpoints.docker.Host}}') ||
        fail 'Cannot determine the Docker endpoint.'
fi
[[ $endpoint == unix://* ]] || fail 'Select a local Unix socket Docker context.'
docker compose --env-file /dev/null -f compose.yml config --quiet ||
    fail 'Check Docker Compose support and the required environment variables.'
metadata=$(docker image inspect --format '{{.Config.User}} {{json .Config.Entrypoint}}' "$ALDECI_IMAGE") ||
    fail 'Cannot inspect the local image. Check Docker access and load the approved image.'
[[ $metadata == 'aldeci ["/app/scripts/docker-entrypoint.sh"]' ]] ||
    fail 'Unexpected image user or entrypoint. Use the production image from the root Dockerfile.'
printf '%s\n' 'Aldeci preflight passed. No services started.'
