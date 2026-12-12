#!/usr/bin/env bash
# Keep the app on a single internal network. Accept only host-loopback clients.
set -euo pipefail
cd -- "$(dirname -- "$0")"
./preflight.sh
stack=(docker compose --env-file /dev/null -p aldeci-onprem -f compose.yml)
"${stack[@]}" up -d --no-build --pull never --wait --wait-timeout 270
id=$("${stack[@]}" ps -q aldeci)
[[ -n $id && $id != *$'\n'* ]] || { echo 'Expected one ALDECI container.' >&2; exit 1; }
network=aldeci-onprem_local
[[ $(docker network inspect --format '{{.Internal}}' "$network") == true ]] ||
    { echo 'Refusing a non-internal application network.' >&2; exit 1; }
[[ $(docker inspect --format '{{len .NetworkSettings.Networks}}' "$id") == 1 ]] ||
    { echo 'The application must have exactly one network.' >&2; exit 1; }
address=$(docker inspect --format '{{with index .NetworkSettings.Networks "aldeci-onprem_local"}}{{.IPAddress}}{{end}}' "$id")
[[ $address =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] ||
    { echo 'Missing application bridge IPv4 address.' >&2; exit 1; }
curl --noproxy '*' -fsS --max-time 5 "http://$address:8000/health" >/dev/null ||
    { echo 'The local Docker bridge is unreachable from this host.' >&2; exit 1; }
echo 'Starting the ALDECI loopback listener on http://127.0.0.1:8000/'
# The listener has no need for the operator environment or Docker credentials.
exec env -i PATH=/usr/bin:/bin "$(command -v socat)" \
    TCP4-LISTEN:8000,bind=127.0.0.1,reuseaddr,fork,max-children=128 \
    "TCP4:$address:8000,connect-timeout=5"
