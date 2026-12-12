#!/usr/bin/env bash
# Stop all writers and suspend restarts/pruning for the entire maintenance window.
# Use only a site-verified, preloaded ALDECI_IMAGE and private local storage.
# backup NEW.tar -> SHA256 HEX. Independently approve the digest before restore.
# restore ARCHIVE.tar APPROVED_HEX aldeci-restore-NAME_state -> new volume only.
# No service startup, cutover or volume deletion. Quarantine any failed restore.
set -euo pipefail
umask 077
if [[ -n ${DOCKER_CONTEXT:-} || ${DOCKER_HOST:-unix:///var/run/docker.sock} != unix:///var/run/docker.sock ]]; then
    echo 'Use the default local Docker Engine socket.' >&2
    exit 1
fi
if [[ -z ${ALDECI_IMAGE:-} || $ALDECI_IMAGE == -* ]]; then
    echo 'Set ALDECI_IMAGE to the approved local production image.' >&2
    exit 1
fi
# No application secrets, registry config, proxy settings or Python startup hooks.
exec env -i PATH="$PATH" python3 -I -S - "$ALDECI_IMAGE" "$@" <<'PY'
import hashlib
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

SOURCE = "aldeci-onprem_state"
LABEL = "org.aldeci.restore"
MARKER = ".aldeci-restore-complete"
USAGE = ("Usage: volume_recovery.sh backup NEW.tar | "
         "restore ARCHIVE.tar APPROVED_SHA256 aldeci-restore-NAME_state")

# The helper runs instead of the image entrypoint, with just one volume mounted.
# Explicit traversal rejects unsupported entries rather than silently skipping them.
HELPER = """
import hashlib, os, re, sys, tarfile, tempfile

action, marker, *params = sys.argv[1:]

def save(path):
    if os.path.basename(path) == marker:
        raise ValueError
    entry = archive.gettarinfo(path)
    if entry is None:
        raise ValueError
    if entry.isdir():
        archive.addfile(entry)
        for name in sorted(os.listdir(path)):
            save(os.path.join(path, name))
    elif entry.type == tarfile.REGTYPE and os.stat(path).st_nlink == 1:
        with open(path, 'rb') as data:
            archive.addfile(entry, data)
    else:
        raise ValueError

def checked(entry, directory):
    # Apply containment checks but retain numeric ownership and original modes.
    tarfile.data_filter(entry, directory)
    if os.path.basename(entry.name) == marker or entry.type not in (
        tarfile.REGTYPE, tarfile.DIRTYPE
    ):
        raise ValueError
    return entry

class Feed:
    # A broken pipe at a member boundary can look like a complete shorter tar.
    # Require every byte of the approved stream, including its end padding.
    def __init__(self):
        self.digest = hashlib.sha256()

    def read(self, size):
        block = sys.stdin.buffer.read(size)
        self.digest.update(block)
        return block

def finish(nonce):
    root = os.stat('.')
    directory = os.open('.', os.O_RDONLY | os.O_DIRECTORY)
    published = False
    try:
        # A hard link publishes all 32 bytes at once, without replacing a file.
        with tempfile.NamedTemporaryFile(dir='.') as staged:
            os.fchmod(staged.fileno(), 0o600)
            staged.write(nonce.encode('ascii'))
            staged.flush()
            os.fsync(staged.fileno())
            os.link(staged.name, marker)
            published = True
        os.utime(directory, ns=(root.st_atime_ns, root.st_mtime_ns))
        os.fsync(directory)
    except BaseException:
        if published:
            os.unlink(marker)
            os.fsync(directory)
        raise
    finally:
        os.close(directory)

if action == 'backup':
    with tarfile.open(fileobj=sys.stdout.buffer, mode='w|') as archive:
        save('.')
else:
    nonce, expected = params
    if action != 'restore' or not re.fullmatch('[0-9a-f]{32}', nonce) or os.listdir('.'):
        raise ValueError
    feed = Feed()
    with tarfile.open(fileobj=feed, mode='r|') as archive:
        # Tarfile otherwise treats some ownership and mode errors as nonfatal.
        archive.errorlevel = 2
        archive.extractall(numeric_owner=True, filter=checked)
        # Parent-first archives are synced in reverse, with the volume root last.
        for entry in reversed(archive.getmembers()):
            actual = os.stat(entry.name, follow_symlinks=False)
            if (actual.st_uid, actual.st_gid, actual.st_mode & 0o7777) != (
                entry.uid, entry.gid, entry.mode
            ) or (entry.isfile() and actual.st_size != entry.size):
                raise ValueError
            fd = os.open(entry.name, os.O_RDONLY | os.O_NOFOLLOW)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
    while feed.read(1024 * 1024):
        pass
    if feed.digest.hexdigest() != expected:
        raise ValueError
    finish(nonce)
"""


def require(ok, reason):
    if not ok:
        raise SystemExit(reason)


def docker(*args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE):
    result = subprocess.run(
        ["docker", "--host=unix:///var/run/docker.sock", "--config", config, *args],
        stdin=stdin, stdout=stdout, stderr=subprocess.DEVNULL, check=True,
    )
    return (result.stdout or b"").decode().strip()


def idle(name):
    require(not docker("ps", "-q", "--filter", "volume=" + name),
            "Stop all containers using the volume before recovery.")


def local(name):
    info = docker("volume", "inspect", "--format", "{{.Driver}} {{json .Options}}", name)
    require(info in ("local null", "local {}"), "Expected a plain local Docker volume.")
    idle(name)


def helper(name, stream, action, *params):
    saving = action == "backup"
    mount = f"type=volume,src={name},dst=/state,volume-nocopy"
    docker(
        "run", "--rm", "--pull=never", "--network=none", "--no-healthcheck",
        "--log-driver=none", "--read-only", "--user=0:0", "--workdir=/state",
        "--mount", mount + (",readonly" if saving else ""),
        *([] if saving else ["--interactive"]),
        "--entrypoint=/usr/local/bin/python3", image_id, "-I", "-S", "-c", HELPER,
        action, MARKER, *params,
        stdin=subprocess.DEVNULL if saving else stream,
        stdout=stream if saving else subprocess.DEVNULL,
    )
    idle(name)


def validate(stream):
    # Only our uncompressed, root-first, parent-before-child tree is supported.
    stream.seek(0)
    seen = {}
    with tarfile.open(fileobj=stream, mode="r:") as archive:
        for item in archive:
            name = item.name
            directory = item.type == tarfile.DIRTYPE
            if not seen:
                require(name == "." and directory, "Missing volume root.")
            else:
                parent, _, leaf = name.rpartition("/")
                require(leaf != MARKER, "Reserved restore marker in archive.")
                require(seen.get(parent) and leaf not in ("", ".", ".."),
                        "Unexpected archive path.")
            require(name not in seen and not item.issparse() and not item.linkname
                    and 0 <= item.uid < 2**32 - 1 and 0 <= item.gid < 2**32 - 1
                    and 0 <= item.mode <= 0o1777 and item.size >= 0
                    and ((directory and not item.size) or item.type == tarfile.REGTYPE),
                    "Unsupported or duplicate archive entry.")
            seen[name] = directory
        require(False in seen.values(), "Refusing an empty state volume.")
        stream.seek(archive.offset)
        tail = stream.read(tarfile.RECORDSIZE + 1025)
        require(1024 <= len(tail) <= tarfile.RECORDSIZE + 1024 and not any(tail),
                "Incomplete or unexpected archive ending.")


def backup(path):
    require(not os.path.lexists(path), "Backup path already exists.")
    local(SOURCE)
    with tempfile.NamedTemporaryFile(dir=path.parent) as staged:
        helper(SOURCE, staged, "backup")
        os.fsync(staged.fileno())
        validate(staged)
        staged.seek(0)
        digest = hashlib.file_digest(staged, "sha256").hexdigest()
        os.link(staged.name, path)  # Publish without replacing another writer.
    directory = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
    print("SHA256", digest)


def restore(path, expected, name):
    require(re.fullmatch(r"aldeci-restore-[a-z0-9][a-z0-9-]{0,39}_state", name),
            "Use a new aldeci-restore-NAME_state volume.")
    require(re.fullmatch("[0-9a-f]{64}", expected), "Supply an approved SHA-256.")
    # Validate and feed the same private, anonymous copy, never reopen the input.
    with tempfile.TemporaryFile(buffering=0) as staged:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as source:
            require(stat.S_ISREG(os.fstat(fd).st_mode), "Expected a regular archive.")
            shutil.copyfileobj(source, staged)
        staged.seek(0)
        require(hashlib.file_digest(staged, "sha256").hexdigest() == expected,
                "Archive SHA-256 mismatch.")
        validate(staged)
        staged.seek(0)
        idle(SOURCE)
        volumes = docker("volume", "ls", "--format", "{{.Name}}").splitlines()
        require(name not in volumes, "Restore volume already exists.")
        # Docker create is idempotent. Prove this call created the target even
        # if another operator claimed the requested name after the list check.
        nonce = secrets.token_hex(16)
        docker("volume", "create", "--driver", "local", "--label", LABEL + "=" + nonce, name)
        label = docker("volume", "inspect", "--format", '{{index .Labels "' + LABEL + '"}}', name)
        require(label == nonce, "Cannot confirm a newly created volume; inspect manually.")
        local(name)
        helper(name, staged, "restore", nonce, expected)
    print("Restored isolated volume:", name)


try:
    ref, *args = sys.argv[1:]
    require((len(args) == 2 and args[0] == "backup") or
            (len(args) == 4 and args[0] == "restore"), USAGE)
    require(sys.platform == "linux", "Native Linux is required.")
    with tempfile.TemporaryDirectory() as config:
        info = docker("image", "inspect", "--format",
                      "{{.Id}} {{.Config.User}} {{json .Config.Entrypoint}}", ref)
        image_id, _, metadata = info.partition(" ")
        require(re.fullmatch("sha256:[0-9a-f]{64}", image_id) and
                metadata == 'aldeci ["/app/scripts/docker-entrypoint.sh"]',
                "Expected the production image; verify against the approved release.")
        if args[0] == "backup":
            backup(Path(args[1]))
        else:
            restore(Path(args[1]), *args[2:])
except Exception:
    # Never print Docker commands, filenames, archive members or daemon output.
    sys.exit("Volume recovery failed. Check image, storage and Docker state; "
             "quarantine any newly created volume.")
PY
