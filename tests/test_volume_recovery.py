"""Run the actual archive helpers in local fixtures, never a Docker daemon."""

import hashlib
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "deploy/onprem/volume_recovery.sh"
SOURCE = "aldeci-onprem_state"
TARGET = "aldeci-restore-run001_state"

# Only these stubbed Docker calls are permitted. Execute the actual helper code
# in the temporary volume directories so tests exercise real tar round trips.
DOCKER = r"""
import os, sys
from pathlib import Path

base = Path(__file__).resolve().parent.parent
store = base / "volumes"
assert not any(k in os.environ for k in ("FIXOPS_API_TOKEN", "FIXOPS_JWT_SECRET", "HTTPS_PROXY"))
args = sys.argv[1:]
assert args[:2] == ["--host=unix:///var/run/docker.sock", "--config"]
assert not list(Path(args[2]).iterdir())
args = args[3:]
mode = (base / "mode").read_text()
with (base / "calls").open("a") as log:
    print(*args[:2], file=log)
if args[:2] == ["image", "inspect"]:
    assert args[-1] == "aldeci:offline"
    user = "wrong" if mode == "wrong-image" else "aldeci"
    print("sha256:" + "f"*64, user, '["/app/scripts/docker-entrypoint.sh"]')
elif args[:2] == ["volume", "inspect"]:
    assert (store / args[-1]).is_dir()
    if "Labels" in args[-2]:
        print((base / "nonce").read_text())
    else:
        print("local null" if mode != "nonlocal" else "nfs null")
elif args[:2] == ["ps", "-q"]:
    assert args[2] == "--filter" and args[-1].startswith("volume=")
    if mode == "busy":
        print("writer")
elif args[:2] == ["volume", "ls"]:
    if mode == "daemon-failure":
        sys.exit("private-diagnostic")
    for item in store.iterdir():
        print(item.name)
elif args[:2] == ["volume", "create"]:
    assert args[2:5] == ["--driver", "local", "--label"]
    assert args[-1].startswith("aldeci-restore-") and args[-1].endswith("_state")
    target = store / args[-1]
    target.mkdir()
    if mode == "populated":
        (target / ".old").write_text("keep")
    nonce = args[-2].split("=")[1]
    (base / "nonce").write_text("other" if mode == "race" else nonce)
elif args[0] == "run":
    for flag in ("--rm", "--pull=never", "--network=none", "--read-only",
                 "--log-driver=none", "--no-healthcheck", "--user=0:0",
                 "--workdir=/state", "--entrypoint=/usr/local/bin/python3"):
        assert flag in args
    assert not any(arg.startswith(("-e", "--env")) for arg in args)
    assert args.count("--mount") == 1
    mount = args[args.index("--mount")+1]
    name = mount.split(",")[1].split("=")[1]
    saving = args[-1] == "backup"
    assert mount == f"type=volume,src={name},dst=/state,volume-nocopy" + (",readonly" if saving else "")
    assert saving == (name == "aldeci-onprem_state")
    assert ("--interactive" in args) != saving
    assert args[-6] == "sha256:" + "f"*64
    assert args[-5:-2] == ["-I", "-S", "-c"]
    if mode == "helper-failure":
        print("private-diagnostic")
        sys.exit("private-diagnostic")
    os.chdir(store / name)
    os.execv(sys.executable, [sys.executable, *args[-5:]])
else:
    raise AssertionError(args[:2])
"""


class VolumeRecovery(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        for name in ("env", "bash"):
            (self.bin / name).symlink_to(shutil.which(name))
        (self.bin / "python3").symlink_to(sys.executable)
        stub = self.bin / "docker"
        stub.write_text(f"#!{sys.executable} -I\n" + DOCKER)
        stub.chmod(0o700)
        self.calls = self.root / "calls"
        self.calls.touch()
        self.source = self.root / "volumes" / SOURCE
        self.target = self.source.parent / TARGET
        self.archive = self.root / "private snapshot.tar"
        self.source.mkdir(parents=True)
        (self.source / ".data").mkdir(mode=0o750)
        (self.source / ".data" / "users.db").write_bytes(b"private-payload")
        (self.source / ".data" / "users.db").chmod(0o640)
        (self.source / "state.db-wal").write_bytes(b"uncheckpointed")
        (self.source / ".hidden").touch()

    def cli(self, *args, mode="", ok=False, **env):
        (self.root / "mode").write_text(mode)
        result = subprocess.run(
            [str(SCRIPT), *args],
            cwd=self.root,
            env={
                "PATH": str(self.bin),
                "FIXOPS_API_TOKEN": "private-token",
                "FIXOPS_JWT_SECRET": "private-key",
                "HTTPS_PROXY": "private-proxy",
                "ALDECI_IMAGE": "aldeci:offline",
                **env,
            },
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertNotIn("private-", result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(result.returncode, 0 if ok else 1, result.stderr)
        if not ok:
            self.assertFalse(result.stdout)
        return result.stdout

    def backup(self):
        receipt = self.cli("backup", self.archive, ok=True)
        digest = hashlib.sha256(self.archive.read_bytes()).hexdigest()
        self.assertEqual(receipt, f"SHA256 {digest}\n")
        self.assertEqual(self.archive.stat().st_mode & 0o777, 0o600)
        return digest

    @staticmethod
    def tree(path):
        files = {}
        for item in (path, *path.rglob("*")):
            info = item.stat()
            files[item.relative_to(path)] = (
                info.st_uid,
                info.st_gid,
                info.st_mode,
                item.read_bytes() if item.is_file() else None,
            )
        return files

    def test_full_round_trip_and_refusal_to_reuse_names(self):
        baseline = self.tree(self.source)
        digest = self.backup()
        self.cli("backup", self.archive)
        self.cli("restore", self.archive, digest, TARGET, ok=True)
        self.assertEqual(self.tree(self.target), baseline)
        self.cli("restore", self.archive, digest, TARGET)
        self.assertEqual(self.tree(self.target), baseline)
        self.assertEqual(self.tree(self.source), baseline)
        self.assertEqual(self.calls.read_text().count("volume create"), 1)
        self.assertEqual(self.calls.read_text().count("run --rm"), 2)

    def test_backup_rejects_unsafe_conditions_and_partial_output(self):
        for mode in ("busy", "nonlocal", "wrong-image", "helper-failure"):
            with self.subTest(mode=mode):
                self.cli("backup", self.archive, mode=mode)
                self.assertFalse(self.archive.exists())
        (self.source / "unsupported").symlink_to("state.db-wal")
        self.cli("backup", self.archive)
        self.assertFalse(self.archive.exists())
        shutil.rmtree(self.source)
        self.cli("backup", self.archive)
        self.assertFalse(self.archive.exists())

    def test_remote_endpoint_and_missing_image_never_call_docker(self):
        self.cli("backup", self.archive, DOCKER_HOST="tcp://remote:2375")
        self.cli("backup", self.archive, DOCKER_CONTEXT="remote")
        self.cli("backup", self.archive, ALDECI_IMAGE="")
        self.assertFalse(self.calls.read_text())

    def test_restore_refuses_bad_digest_or_target_before_creation(self):
        digest = self.backup()
        for target in (SOURCE, "other", "aldeci-restore-_state", "aldeci-restore-a"):
            self.cli("restore", self.archive, digest, target)
        for mode in ("busy", "daemon-failure"):
            self.cli("restore", self.archive, digest, TARGET, mode=mode)
        self.cli("restore", self.archive, "0" * 64, TARGET)
        self.cli("restore", self.archive, "invalid", TARGET)
        self.assertNotIn("volume create", self.calls.read_text())

    def test_structure_must_be_valid_even_with_matching_digest(self):
        for name, kind in (("../file", tarfile.REGTYPE), ("./link", tarfile.SYMTYPE)):
            with tarfile.open(self.archive, "w") as archive:
                root = tarfile.TarInfo(".")
                root.type = tarfile.DIRTYPE
                archive.addfile(root)
                archive.addfile(tarfile.TarInfo("./ordinary"))
                unexpected = tarfile.TarInfo(name)
                unexpected.type = kind
                archive.addfile(unexpected)
            digest = hashlib.sha256(self.archive.read_bytes()).hexdigest()
            self.cli("restore", self.archive, digest, TARGET)
        self.assertNotIn("volume create", self.calls.read_text())

    def test_creation_race_cannot_reuse_a_volume(self):
        digest = self.backup()
        self.cli("restore", self.archive, digest, TARGET, mode="race")
        self.assertTrue(self.target.is_dir())
        self.assertEqual(self.calls.read_text().count("run --rm"), 1)

    def test_nonempty_target_is_not_modified(self):
        digest = self.backup()
        self.cli("restore", self.archive, digest, TARGET, mode="populated")
        self.assertEqual(os.listdir(self.target), [".old"])
        self.assertEqual((self.target / ".old").read_text(), "keep")

    def test_failed_restore_retains_volume_for_manual_inspection(self):
        digest = self.backup()
        self.cli("restore", self.archive, digest, TARGET, mode="helper-failure")
        self.assertTrue(self.target.is_dir())
        self.assertNotIn("volume rm", self.calls.read_text())


if __name__ == "__main__":
    unittest.main()
