#!/usr/bin/env bash
# Keep the app on a single internal network. Accept only host-loopback clients.
set -euo pipefail
cd -- "$(dirname -- "$0")"
mode=${1:-}
project=aldeci-onprem
fail() { echo "$1" >&2; exit 1; }
if [[ $mode == --restore && $# == 2 ]]; then
    export LC_ALL=C
    [[ $2 =~ ^aldeci-restore-[a-z0-9][a-z0-9-]{0,39}_state$ ]] ||
        fail 'Use an isolated aldeci-restore-NAME_state volume.'
    [[ -z ${DOCKER_CONTEXT:-} && ${DOCKER_HOST:-unix:///var/run/docker.sock} == unix:///var/run/docker.sock ]] ||
        fail 'Use the default local Docker Engine socket for restores.'
    export DOCKER_HOST=unix:///var/run/docker.sock ALDECI_RESTORE_VOLUME="$2"
    project=${2%_state}
elif (( $# > 1 )) || [[ $# == 1 && $mode != --first-login ]]; then
    echo 'Usage: ./serve-local.sh [--first-login | --restore aldeci-restore-NAME_state]' >&2
    exit 2
fi
./preflight.sh
stack=(docker compose --env-file /dev/null -p "$project" -f compose.yml)
if [[ $mode == --restore ]]; then
    stack+=(-f restore.compose.yml)
fi
bound=$(ss -H -ltn 'sport = :8000')
[[ -z $bound ]] || { echo 'Host port 8000 is in use. No changes made.' >&2; exit 1; }
existing=$("${stack[@]}" ps -q aldeci)

check_writers() {
    local key ids
    for key in volume=aldeci-onprem_state label=com.docker.compose.project=aldeci-onprem; do
        ids=$(docker ps --no-trunc -q --filter "$key")
        [[ -z $ids ]] || fail 'Stop the original installation and writers before serving a restore.'
    done
    ids=$(docker ps --no-trunc -q --filter "volume=$ALDECI_RESTORE_VOLUME")
    [[ $ids == "$1" ]] || fail 'Unexpected container using the restored volume.'
}

if [[ $mode == --restore ]]; then
    [[ -z $existing ]] || fail 'Stop the running recovery project before launching it.'
    check_writers ""
    # Refuse a missing, stale or misdirected overlay before starting any service.
    # Never echo resolved Compose configuration (it includes the operator secrets).
    "${stack[@]}" config --format json | python3 -I -S -c '
import json, sys
project, target, image = sys.argv[1:]
cfg = json.load(sys.stdin)
service = cfg["services"]["aldeci"]
volume = cfg["volumes"]["state"]
mounts = service["volumes"]
ok = (cfg["name"] == project and list(cfg["services"]) == ["aldeci"]
      and volume.get("external") is True and volume["name"] == target
      and service["image"] == image and not service.get("ports")
      and len(mounts) == 2
      and {v["target"] for v in mounts} == {"/app/data", "/app/.fixops_data"}
      and all(v["type"] == "volume" and v["source"] == "state"
              and not v.get("read_only") for v in mounts))
sys.exit(not ok)
' "$project" "$ALDECI_RESTORE_VOLUME" "$ALDECI_IMAGE" 2>/dev/null ||
        fail 'The restore overlay must use the requested external volume for both data paths.'
    image_id=$(docker image inspect --format '{{.Id}}' "$ALDECI_IMAGE")
    [[ $image_id =~ ^sha256:[0-9a-f]{64}$ ]] || fail 'Cannot identify the approved local image.'
    info=$(docker volume inspect --format '{{.Driver}} {{json .Options}} {{index .Labels "org.aldeci.restore"}}' "$ALDECI_RESTORE_VOLUME")
    nonce=${info##* }
    [[ $nonce =~ ^[0-9a-f]{32}$ && ( $info == "local null $nonce" || $info == "local {} $nonce" ) ]] ||
        fail 'Expected a local volume labelled by the ALDECI restore tool.'
    # The marker is the last write of a successful restore. Read one fixed
    # regular file only, without following links or loading app startup code.
    config=$(mktemp -d)
    checked=false
    env -i PATH="$PATH" docker --host="$DOCKER_HOST" --config "$config" run \
        --rm --pull=never --network=none --read-only --no-healthcheck --log-driver=none \
        --user=0:0 --workdir=/state --entrypoint=/usr/local/bin/python3 \
        --mount "type=volume,src=$ALDECI_RESTORE_VOLUME,dst=/state,volume-nocopy,readonly" \
        "$image_id" -I -S -c '
import os, stat, sys
marker = ".aldeci-restore-complete"
fd = os.open(marker, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
s = os.fstat(fd)
ok = (stat.S_ISREG(s.st_mode) and s.st_nlink == 1 and s.st_size == 32
      and s.st_uid == os.geteuid() and stat.S_IMODE(s.st_mode) == 0o600
      and os.read(fd, 33) == sys.argv[1].encode("ascii")
      and any(name != marker for name in os.listdir(".")))
sys.exit(not ok)
' "$nonce" >/dev/null 2>&1 && checked=true
    rmdir "$config"
    [[ $checked == true ]] || fail 'Missing or invalid restore completion marker. Do not serve this volume.'
    check_writers ""
fi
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
if [[ $mode == --restore ]]; then
    # Compose may abbreviate IDs; compare only a resolved full container ID
    # with the volume writer list from docker ps --no-trunc.
    [[ $id =~ ^[0-9a-f]{12,64}$ ]] || fail 'Invalid recovery container identifier.'
    full_id=$(docker inspect --type container --format '{{.Id}}' "$id") ||
        fail 'Cannot resolve the recovery container identifier.'
    [[ $full_id =~ ^[0-9a-f]{64}$ && $full_id == "$id"* ]] ||
        fail 'Unexpected recovery container identifier.'
    id=$full_id
    check_writers "$id"
    actual=$(docker inspect --format '{{.Image}} {{index .Config.Labels "com.docker.compose.project"}} {{if or .HostConfig.PublishAllPorts .HostConfig.PortBindings}}published{{else}}private{{end}}' "$id")
    [[ $actual == "$image_id $project private" ]] || fail 'Unexpected restore image, project or published ports.'
    mounts=$(docker inspect --format '{{range .Mounts}}{{println .Type .Name .Destination .RW}}{{end}}' "$id")
    data="volume $ALDECI_RESTORE_VOLUME /app/data true"
    alias_path="volume $ALDECI_RESTORE_VOLUME /app/.fixops_data true"
    [[ $mounts == "$data"$'\n'"$alias_path" || $mounts == "$alias_path"$'\n'"$data" ]] ||
        fail 'The running container does not use the restored volume for both data paths.'
fi
network=${project}_local
[[ $(docker network inspect --format '{{.Internal}}' "$network") == true ]] ||
    { echo 'Refusing a non-internal application network.' >&2; exit 1; }
[[ $(docker inspect --format '{{len .NetworkSettings.Networks}}' "$id") == 1 ]] ||
    { echo 'The application must have exactly one network.' >&2; exit 1; }
address=$(docker inspect --format '{{with index .NetworkSettings.Networks "'"$network"'"}}{{.IPAddress}}{{end}}' "$id")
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
