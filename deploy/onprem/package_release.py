"""Build or check an ALDECI offline release without contacting Docker or a registry."""

import argparse
import hashlib
import io
import json
import os
import re
import stat
import sys
import tarfile
import tempfile
from pathlib import Path

KIT = Path(__file__).resolve().parent
FILES = (
    "README.md",
    "PACKAGE.md",
    "METADATA.md",
    "HANDOFF.md",
    "RECOVERY.md",
    "compose.yml",
    "restore.compose.yml",
    "preflight.sh",
    "serve-local.sh",
    "volume_recovery.sh",
    "package_release.py",
    "handoff_gate.py",
    "health_report.py",
    "retention.py",
    "site_acceptance.py",
    "site_checks.json",
    "soak.py",
    "sqlite_recovery.py",
)
PAYLOAD = ["image.tar", *("onprem/" + name for name in FILES)]
LIMIT = 1024 * 1024
HEX = r"[0-9a-f]{64}"
BLOB = rf"blobs/sha256/{HEX}"


class Invalid(ValueError):
    pass


def require(ok, message):
    if not ok:
        raise Invalid(message)


def unique_object(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate JSON key")
    return obj


def reject_constant(_):
    raise Invalid("invalid JSON constant")


def parse_json(raw):
    return json.loads(
        raw.decode("utf-8"),
        object_pairs_hook=unique_object,
        parse_constant=reject_constant,
    )


def regular(path):
    def opener(name, flags):
        return os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK)

    source = open(path, "rb", opener=opener)
    if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
        source.close()
        raise Invalid("expected a regular file")
    return source


def sha256(source):
    return hashlib.file_digest(source, "sha256").hexdigest()


def small_file(archive, name):
    entry = archive.getmember(name)
    require(0 < entry.size <= LIMIT, "invalid metadata size")
    return archive.extractfile(entry).read()


def check_end(archive):
    # tar readers normally ignore further content after the first end marker.
    archive.fileobj.seek(archive.offset)
    tail = archive.fileobj.read(tarfile.RECORDSIZE + 1025)
    require(
        1024 <= len(tail) <= tarfile.RECORDSIZE + 1024 and not any(tail),
        "invalid tar ending",
    )


def inspect_image(source, image, revision):
    require(re.fullmatch("[0-9a-f]{40}", revision), "expected a full lowercase Git SHA")
    require(
        re.fullmatch(r"[a-z0-9]+(?:[._/-][a-z0-9]+)*:" + revision, image),
        "expected a local image tagged with that revision",
    )
    with tarfile.open(fileobj=source, mode="r:") as saved:
        names = set()
        for entry in saved:
            require(
                len(names) < 4096 and entry.name not in names,
                "unexpected Docker save layout",
            )
            names.add(entry.name)
            if entry.isdir():
                require(
                    re.fullmatch(rf"blobs(?:/sha256)?|{HEX}", entry.name),
                    "unexpected image directory",
                )
                continue
            require(
                entry.type == tarfile.REGTYPE
                and not entry.issparse()
                and re.fullmatch(
                    rf"manifest\.json|repositories|index\.json|oci-layout|{BLOB}|"
                    rf"{HEX}\.json|{HEX}/(?:layer\.tar|VERSION|json)",
                    entry.name,
                ),
                "unexpected image file",
            )
        check_end(saved)
        rows = parse_json(small_file(saved, "manifest.json"))
        require(isinstance(rows, list) and len(rows) == 1, "save exactly one image")
        row = rows[0]
        # Docker may expand a short local name in the saved manifest.
        aliases = [image]
        if "/" not in image:
            aliases.append("docker.io/library/" + image)
        elif "." not in image.split("/")[0] and not image.startswith("localhost/"):
            aliases.append("docker.io/" + image)
        require(
            any(row["RepoTags"] == [name] for name in aliases),
            "expected exactly the requested image tag",
        )
        layers = row["Layers"]
        require(
            isinstance(layers, list)
            and layers
            and all(
                re.fullmatch(rf"{BLOB}|{HEX}/layer\.tar", layer)
                and saved.getmember(layer).size > 0
                for layer in layers
            ),
            "expected image layers",
        )
        config = small_file(saved, row["Config"])
        digest = hashlib.sha256(config).hexdigest()
        require(
            row["Config"] in {digest + ".json", "blobs/sha256/" + digest},
            "incorrect image config digest",
        )
        metadata = parse_json(config)
    settings = metadata["config"]
    require(
        metadata["os"] == "linux"
        and re.fullmatch("[a-z0-9_]+", metadata["architecture"]),
        "expected Linux image",
    )
    require(
        settings["User"] == "aldeci"
        and settings["Entrypoint"] == ["/app/scripts/docker-entrypoint.sh"],
        "expected the production Dockerfile user and entrypoint",
    )
    labels = settings.get("Labels")
    require(labels is None or isinstance(labels, dict), "invalid image labels")
    require(
        (labels or {}).get("org.opencontainers.image.revision", revision) == revision,
        "image revision mismatch",
    )
    env = settings.get("Env")
    require(env is None or isinstance(env, list), "invalid image environment")
    for variable in env or []:
        require(
            variable.partition("=")[0] not in {"FIXOPS_API_TOKEN", "FIXOPS_JWT_SECRET"},
            "remove runtime credentials from image",
        )
    return {
        "reference": image,
        "id": "sha256:" + digest,
        "platform": "linux/" + metadata["architecture"],
    }


def mode(name):
    return 0o755 if name.endswith(".sh") else 0o644


def add(archive, name, source, size):
    info = tarfile.TarInfo(name)
    info.mode, info.size = mode(name), size
    archive.addfile(info, source)


def describe(archive, image, revision, *, complete):
    expected = PAYLOAD + (["manifest.json"] if complete else [])
    for idx, entry in enumerate(archive):
        require(
            idx < len(expected)
            and entry.name == expected[idx]
            and entry.mode == mode(entry.name)
            and entry.type == tarfile.REGTYPE
            and not entry.issparse()
            and not entry.pax_headers
            and (entry.name == "image.tar" or 0 < entry.size <= LIMIT),
            "unexpected release member or permissions",
        )
    require(len(archive.members) == len(expected), "incomplete release")
    check_end(archive)
    with archive.extractfile("image.tar") as source:
        identity = inspect_image(source, image, revision)
    files = {}
    for name in PAYLOAD:
        with archive.extractfile(name) as source:
            files[name] = {
                "size": archive.getmember(name).size,
                "sha256": sha256(source),
            }
    record = {
        "schema": "aldeci.release.v1",
        "revision": revision,
        "image": identity,
        "files": files,
    }
    return (json.dumps(record, indent=2, sort_keys=True) + "\n").encode()


def build(args):
    if os.path.lexists(args.output):
        raise Invalid("output already exists")
    with tempfile.TemporaryDirectory(dir=args.output.parent) as temp:
        stage = Path(temp) / "release.tar"
        # GNU size fields support images larger than the classic tar limit.
        with tarfile.open(stage, "w", format=tarfile.GNU_FORMAT) as archive:
            for name in PAYLOAD:
                path = args.input if name == "image.tar" else KIT / Path(name).name
                with regular(path) as source:
                    size = os.fstat(source.fileno()).st_size
                    require(
                        name == "image.tar" or 0 < size <= LIMIT,
                        "invalid operator file size",
                    )
                    add(archive, name, source, size)
        # Hash the actual staged bytes, not a second read of mutable inputs.
        with tarfile.open(stage, "r:") as archive:
            manifest = describe(archive, args.image, args.revision, complete=False)
        with tarfile.open(stage, "a", format=tarfile.GNU_FORMAT) as archive:
            add(archive, "manifest.json", io.BytesIO(manifest), len(manifest))
        stage.chmod(0o600)
        with stage.open("rb") as source:
            digest = sha256(source)
        # Atomic publication, even if another writer raced us.
        os.link(stage, args.output)
    return digest, json.loads(manifest)


def verify(args):
    require(re.fullmatch(HEX, args.sha256), "expected a lowercase SHA-256 digest")
    with regular(args.input) as source:
        require(sha256(source) == args.sha256, "release SHA-256 mismatch")
        source.seek(0)
        with tarfile.open(fileobj=source, mode="r:") as archive:
            raw = small_file(archive, "manifest.json")
            manifest = parse_json(raw)
            expected = describe(
                archive,
                manifest["image"]["reference"],
                manifest["revision"],
                complete=True,
            )
            require(raw == expected, "release manifest mismatch")
    return args.sha256, manifest


def check_image(args):
    # The release digest belongs to the original kit, not to this new export.
    require(len(args.receipt) == 1, "provide exactly one approved receipt")
    with regular(args.receipt[0]) as source:
        raw = source.read(LIMIT + 1)
    require(0 < len(raw) <= LIMIT, "invalid receipt size")
    receipt = parse_json(raw)
    require(
        isinstance(receipt, dict)
        and receipt.keys() == {"sha256", "revision", "image"}
        and isinstance(receipt["sha256"], str)
        and re.fullmatch(HEX, receipt["sha256"])
        and isinstance(receipt["revision"], str),
        "invalid release receipt",
    )
    image = receipt["image"]
    require(
        isinstance(image, dict)
        and image.keys() == {"reference", "platform", "id"}
        and all(isinstance(value, str) for value in image.values()),
        "invalid receipt image",
    )
    with regular(args.input) as source:
        actual = inspect_image(source, image["reference"], receipt["revision"])
    require(actual == image, "image config or platform differs from receipt")
    return receipt["sha256"], receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("build")
    create.add_argument("input", type=Path, metavar="IMAGE_TAR")
    create.add_argument("output", type=Path, metavar="RELEASE_TAR")
    create.add_argument("--image", required=True)
    create.add_argument("--revision", required=True)
    check = commands.add_parser("verify")
    check.add_argument("input", type=Path, metavar="RELEASE_TAR")
    check.add_argument("--sha256", required=True)
    loaded = commands.add_parser("check-image", allow_abbrev=False)
    loaded.add_argument("input", type=Path, metavar="FRESH_DOCKER_SAVE_TAR")
    loaded.add_argument(
        "--receipt", type=Path, action="append", required=True, metavar="APPROVED_JSON"
    )
    args = parser.parse_args()
    try:
        action = {"build": build, "verify": verify, "check-image": check_image}
        digest, manifest = action[args.command](args)
    except Invalid as error:
        print(f"Release failed: {error}", file=sys.stderr)
        return 1
    except (
        OSError,
        tarfile.TarError,
        EOFError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        RecursionError,
    ):
        print(
            "Release failed: check input files, archive format and destination",
            file=sys.stderr,
        )
        return 1
    print(
        json.dumps(
            {
                "sha256": digest,
                "revision": manifest["revision"],
                "image": manifest["image"],
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
