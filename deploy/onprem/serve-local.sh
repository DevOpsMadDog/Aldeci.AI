#!/usr/bin/env bash
# Keep the app on a single internal network. Accept only host-loopback clients.
set -euo pipefail
cd -- "$(dirname -- "$0")"
if (( $# > 1 )) || [[ $# == 1 && ${1:-} != --first-login ]]; then
    echo 'Usage: ./serve-local.sh [--first-login]' >&2
    exit 2
fi
mode=${1:-}
./preflight.sh
stack=(docker compose --env-file /dev/null -p aldeci-onprem -f compose.yml)
bound=$(ss -H -ltn 'sport = :8000')
[[ -z $bound ]] || { echo 'Host port 8000 is in use. No changes made.' >&2; exit 1; }
existing=$("${stack[@]}" ps -q aldeci)
if [[ $mode == --first-login ]]; then
    # Once Compose creates the volume, setup cannot be retried on it.
    for tool in ip awk; do
        command -v "$tool" >/dev/null ||
            { echo "First login requires $tool on the host. No changes made." >&2; exit 1; }
    done
    # An installation may already contain inventory or managed keys even if
    # the password account store is empty. Never arm setup on such a volume.
    volumes=$(docker volume ls --format '{{.Name}}')
    [[ -z $existing && $'\n'$volumes$'\n' != *$'\naldeci-onprem_state\n'* ]] ||
        { echo 'First login requires a new installation. Existing data retained.' >&2; exit 1; }
fi
ready=false
loopback=false
listener=
cleanup() {
    if [[ -n $listener ]]; then
        kill "$listener" 2>/dev/null || true
        wait "$listener" 2>/dev/null || true
    fi
    # Do not stop a previously running installation on a failed reattachment.
    if [[ $ready == false && -z $existing ]]; then
        echo 'Launch failed. Stopping the newly started service; retaining its volume.' >&2
        "${stack[@]}" stop aldeci || echo 'Check the Compose service state manually.' >&2
        if [[ $mode == --first-login ]]; then
            echo 'If the volume now exists, use ./serve-local.sh without --first-login and follow site account provisioning. Do not delete the volume.' >&2
        fi
    fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM HUP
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
# The listener has no need for the operator environment or Docker credentials.
env -i PATH=/usr/bin:/bin "$(command -v socat)" \
    TCP4-LISTEN:8000,bind=127.0.0.1,reuseaddr,fork,max-children=128 \
    "TCP4:$address:8000,connect-timeout=5" &
listener=$!
for attempt in {1..10}; do
    kill -0 "$listener" 2>/dev/null || { echo 'The local listener exited.' >&2; exit 1; }
    if curl --noproxy '*' -fs --max-time 3 http://127.0.0.1:8000/health >/dev/null; then
        loopback=true
        break
    fi
    sleep 0.25
done
[[ $loopback == true ]] || { echo 'Loopback health check failed.' >&2; exit 1; }
if [[ $mode == --first-login ]]; then
    if ! gateway=$(ip -4 route get "$address" | awk '{for(i=1;i<NF;i++) if ($i=="src") print $(i+1)}') ||
        [[ ! $gateway =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]]; then
        echo 'Cannot determine the local bridge source address for first login.' >&2
        exit 1
    fi
    "${stack[@]}" exec -T aldeci python -m core.first_admin "$gateway"
fi
ready=true
echo 'ALDECI is ready on http://127.0.0.1:8000/'
wait "$listener"
