"""Exercise the offline release CLI against disposable Docker save fixtures."""

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parents[1] / "deploy/onprem"
FILES = {
    "README.md",
    "RECOVERY.md",
    "METADATA.md",
    "PACKAGE.md",
    "HANDOFF.md",
    "compose.yml",
    "restore.compose.yml",
    "preflight.sh",
    "serve-local.sh",
    "volume_recovery.sh",
    "handoff_gate.py",
    "health_report.py",
    "retention.py",
    "site_acceptance.py",
    "site_checks.json",
    "soak.py",
    "sqlite_recovery.py",
    "package_release.py",
}
REV = "abc123def0" * 4
IMAGE = "aldeci:" + REV


def digest(data):
    return hashlib.sha256(data).hexdigest()


def add(archive, name, data):
    entry = tarfile.TarInfo(name)
    entry.size = len(data)
    archive.addfile(entry, io.BytesIO(data))


class PackageTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.kit = self.root / "kit"
        self.kit.mkdir()
        for name in FILES:
            shutil.copyfile(KIT / name, self.kit / name)
        self.image = self.root / "input.tar"
        self.release = self.root / "installation.tar"
        self.approved = self.root / "approved.json"
        self.save()

    def save(
        self,
        *,
        legacy=False,
        tags=None,
        system="linux",
        extra=None,
        settings=None,
        missing=False,
    ):
        metadata = {
            "os": system,
            "architecture": "amd64",
            "config": {
                "User": "aldeci",
                "Entrypoint": ["/app/scripts/docker-entrypoint.sh"],
                **(settings or {}),
            },
        }
        config = json.dumps(metadata).encode()
        self.config_digest = digest(config)
        layer = b"disposable layer"
        config_name = (
            self.config_digest + ".json"
            if legacy
            else "blobs/sha256/" + self.config_digest
        )
        layer_name = (
            digest(layer) + "/layer.tar" if legacy else "blobs/sha256/" + digest(layer)
        )
        rows = [
            {"Config": config_name, "RepoTags": tags or [IMAGE], "Layers": [layer_name]}
        ]
        with tarfile.open(self.image, "w") as archive:
            add(archive, "manifest.json", json.dumps(rows).encode())
            add(archive, config_name, config)
            if not missing:
                add(archive, layer_name, layer)
            if extra:
                add(archive, extra, b"not for transfer")

    def cli(self, *args, ok=True):
        result = subprocess.run(
            [sys.executable, self.kit / "package_release.py", *args],
            cwd=self.root,
            env={"FIXOPS_API_TOKEN": "test-only-should-not-appear", "PATH": os.defpath},
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0 if ok else 1, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertNotIn("test-only-should-not-appear", result.stdout + result.stderr)
        if ok:
            return json.loads(result.stdout)
        self.assertEqual(result.stdout, "")
        self.assertTrue(result.stderr)

    def build(self, *, revision=REV, ok=True):
        return self.cli(
            "build",
            self.image,
            self.release,
            "--image",
            IMAGE,
            "--revision",
            revision,
            ok=ok,
        )

    def verify(self, *, sha=None, ok=True):
        return self.cli(
            "verify",
            self.release,
            "--sha256",
            sha or digest(self.release.read_bytes()),
            ok=ok,
        )

    def check_image(self, *, ok=True):
        return self.cli("check-image", self.image, "--receipt", self.approved, ok=ok)

    def test_reexport_matches_config_not_tar_bytes(self):
        original = self.image.read_bytes()
        receipt = self.build()
        self.approved.write_text(json.dumps(receipt, indent=2))
        self.save(legacy=True, tags=["docker.io/library/" + IMAGE])
        self.assertNotEqual(original, self.image.read_bytes())
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        self.assertEqual(self.check_image(), receipt)
        self.assertEqual(
            {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}, before
        )

    def test_reexport_rejects_mismatched_image_or_approval(self):
        receipt = self.build()
        image = receipt["image"]
        for wrong in (
            {"revision": "e" * 40},
            {"image": {**image, "platform": "linux/arm64"}},
            {"image": {**image, "reference": "other:" + REV}},
            {"image": {**image, "id": "sha256:" + "f" * 64}},
        ):
            with self.subTest(wrong=wrong):
                self.approved.write_text(json.dumps({**receipt, **wrong}))
                self.check_image(ok=False)
        self.approved.write_text(json.dumps(receipt))
        for options in (
            {"settings": {"Labels": {"build": "different"}}},
            {"tags": ["aldeci:" + "e" * 40]},
            {"settings": {"Labels": {"org.opencontainers.image.revision": "e" * 40}}},
            {"missing": True},
        ):
            with self.subTest(options=options):
                self.save(**options)
                self.check_image(ok=False)
        self.image.write_bytes(b"not an image")
        self.check_image(ok=False)

    def test_reexport_rejects_malformed_or_ambiguous_receipts(self):
        receipt = self.build()
        image = receipt["image"]
        valid = json.dumps(receipt)
        for invalid in (
            "",
            "null",
            "{broken",
            valid + valid,
            valid + (" " * 1024 * 1024),
            valid.replace('"revision":', '"revision": "wrong", "revision":'),
            valid.replace('"id":', '"id": "wrong", "id":'),
            json.dumps({**receipt, "extra": True}),
            json.dumps({**receipt, "image": {**image, "extra": True}}),
            json.dumps({"revision": REV, "image": image}),
            json.dumps({**receipt, "image": {"reference": IMAGE}}),
            json.dumps({**receipt, "image": []}),
            json.dumps({**receipt, "revision": 123}),
            json.dumps({**receipt, "sha256": "g" * 64}),
        ):
            self.approved.write_text(invalid)
            self.check_image(ok=False)
        self.approved.write_text(valid)
        self.cli(
            "check-image",
            self.image,
            "--receipt",
            self.approved,
            "--receipt",
            self.approved,
            ok=False,
        )
        real = self.approved.rename(self.root / "real.json")
        self.approved.symlink_to(real)
        self.check_image(ok=False)

    def test_real_kit_only_and_deterministic_receipt(self):
        for name in (".env", "local.db", "private.pem", "notes.md", "soak.jsonl"):
            (self.kit / name).write_bytes(b"test-only-should-not-appear")
        original = self.image.read_bytes()
        receipt = self.build()
        self.assertEqual(receipt, self.verify(sha=receipt["sha256"]))
        self.assertEqual(receipt["sha256"], digest(self.release.read_bytes()))
        self.assertEqual(receipt["revision"], REV)
        self.assertEqual(
            receipt["image"],
            {
                "reference": IMAGE,
                "platform": "linux/amd64",
                "id": "sha256:" + self.config_digest,
            },
        )
        self.assertNotIn(b"test-only-should-not-appear", self.release.read_bytes())
        self.assertEqual(self.release.stat().st_mode & 0o777, 0o600)
        with tarfile.open(self.release) as release:
            expected = {"onprem/" + name for name in FILES} | {"image.tar"}
            self.assertCountEqual(release.getnames(), expected | {"manifest.json"})
            manifest = json.load(release.extractfile("manifest.json"))
            self.assertEqual(set(manifest["files"]), expected)
            for name in expected:
                data = (
                    original
                    if name == "image.tar"
                    else (self.kit / Path(name).name).read_bytes()
                )
                self.assertEqual(release.extractfile(name).read(), data)
                self.assertEqual(
                    manifest["files"][name], {"size": len(data), "sha256": digest(data)}
                )
                self.assertEqual(
                    release.getmember(name).mode,
                    0o755 if name.endswith(".sh") else 0o644,
                )
        self.assertEqual(original, self.image.read_bytes())
        self.release = self.root / "another.tar"
        self.assertEqual(self.build(), receipt)

    def test_legacy_save(self):
        self.save(legacy=True)
        self.assertEqual(self.build(), self.verify())

    def test_expanded_docker_name(self):
        self.save(tags=["docker.io/library/" + IMAGE])
        self.assertEqual(self.build(), self.verify())

    def test_reject_mismatched_or_incomplete_images(self):
        for options in (
            {"system": "windows"},
            {"tags": [IMAGE, "aldeci:latest"]},
            {"tags": ["aldeci:latest"]},
            {"missing": True},
            {"extra": ".env"},
            {"extra": "manifest.json"},
            {"settings": {"User": "root"}},
            {"settings": {"Entrypoint": []}},
            {"settings": {"Env": ["FIXOPS_JWT_SECRET=test-only-should-not-appear"]}},
            {"settings": {"Labels": {"org.opencontainers.image.revision": "f" * 40}}},
        ):
            with self.subTest(options=options):
                self.save(**options)
                self.build(ok=False)
                self.assertFalse(self.release.exists())
        self.image.write_bytes(b"not a Docker archive")
        self.build(ok=False)
        self.assertFalse(self.release.exists())

    def test_revision_and_operator_files_required(self):
        self.build(revision=REV[:7], ok=False)
        self.build(revision="b" * 40, ok=False)
        target = self.kit / "compose.yml"
        target.unlink()
        self.build(ok=False)
        target.symlink_to(self.image)
        self.build(ok=False)
        self.assertEqual(set(self.root.iterdir()), {self.kit, self.image})

    def test_never_overwrite(self):
        self.release.write_bytes(b"existing")
        self.build(ok=False)
        self.assertEqual(self.release.read_bytes(), b"existing")
        self.release.unlink()
        target = self.root / "not-created"
        self.release.symlink_to(target)
        self.build(ok=False)
        self.assertTrue(self.release.is_symlink())
        self.assertFalse(target.exists())

    def test_verify_checks_independent_digest_and_internal_payload(self):
        self.build()
        self.verify(sha="f" * 64, ok=False)
        original = self.release.read_bytes()
        for before, after in [
            (b"disposable layer", b"disposable Layer"),
            (b"aldeci.release.v1", b"aldeci.release.v2"),
        ]:
            changed = original.replace(before, after)
            self.assertNotEqual(original, changed)
            self.release.write_bytes(changed)
            self.verify(ok=False)
            self.assertEqual(self.release.read_bytes(), changed)
        self.release.write_bytes(original + b"unexpected")
        self.verify(ok=False)
        self.release.write_bytes(original[:4096])
        self.verify(ok=False)

    def test_reject_extra_members_without_extraction(self):
        self.build()
        with tarfile.open(self.release, "a") as archive:
            add(archive, "../unexpected", b"no")
            add(archive, "onprem/README.md", b"duplicate")
        self.verify(ok=False)
        self.assertEqual(set(self.root.iterdir()), {self.kit, self.image, self.release})


if __name__ == "__main__":
    unittest.main()
