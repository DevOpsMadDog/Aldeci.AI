# Make and check an offline ALDECI release

Use Python 3.11+ on Linux. The packager uses only the standard library. It
does not build, pull, load or run images, invoke Git or Docker, or require
operator credentials. The input is a **single, uncompressed Docker save tar**
of the approved production image for one target architecture. Do not use
`docker export`, an OCI-only archive or a tar of a running installation.

## On the release host

Use a clean, reviewed checkout at the exact commit used to build the image
from the root Dockerfile. Ensure the local image is already tagged
`aldeci:<full lowercase 40-character Git commit>`. Use a private, empty,
local directory outside the checkout, on a filesystem supporting hard links.
Budget space for the image tar and the release tar together. Stop if any
command fails. For example, from the repository root:

```sh
set -eu
revision=$(git rev-parse --verify HEAD)
test -z "$(git status --porcelain)"
image="aldeci:$revision"
work=$(mktemp -d)
docker image save "$image" > "$work/image.tar"
python3 deploy/onprem/package_release.py build "$work/image.tar" \
  "$work/aldeci.tar" --image "$image" --revision "$revision" > "$work/aldeci-receipt.json"
cat "$work/aldeci-receipt.json"
printf 'Release directory: %s\n' "$work"
```

The example uses a new directory for every run. With an existing save tar,
skip the save and pass its path directly. Use simple lowercase repository
names without a registry port. The tool rejects existing output names,
including dangling symlinks. It writes a private staging copy and publishes
the result as a new file only after inspecting the staged payload. A host
interruption can leave temporary files. Keep inputs and outputs private and
unchanged throughout both commands.

The JSON receipt includes the complete archive SHA-256, Git revision, image
reference, image ID (config digest) and Linux platform. Compare these with the
approved build record. Approve the receipt through your site's authenticated
release process and deliver it independently of the tar. Supply a trusted
copy of this revision's `package_release.py` separately for verification.
Do not execute the copy inside an unchecked release.

When using a candidate from GitHub Actions, unzip the downloaded artifact
into a new private directory. It contains `aldeci-onprem.tar`, a checksum
for that tar, and `aldeci-receipt.json`. The ZIP checksum is different.
Use the build job's receipt and revision as inputs to independent approval.
The bundled checksum and JSON are convenient for comparison, not an
independent trust channel. They are not signed.

## On the offline host

Set `RELEASE` to the local release tar path and `APPROVED_SHA256` to the
lowercase hex digest from the independent approved receipt. Do **not**
derive the expected digest from the file you just received.

```sh
set -eu
verified=$(python3 /trusted/package_release.py verify "$RELEASE" --sha256 "$APPROVED_SHA256")
printf '%s\n' "$verified"
ALDECI_IMAGE=$(printf '%s\n' "$verified" | python3 -c 'import json,sys; print(json.load(sys.stdin)["image"]["reference"])')
export ALDECI_IMAGE
```

Require exit zero and compare the printed revision, image reference, ID and
platform to the approved receipt and host. On failure, stop before extraction.
Verification is read-only; it checks the outer digest, exact payload names,
file types, modes, sizes, individual SHA-256 values and image metadata without
extracting any files. The release contains `manifest.json`, `image.tar` and
`onprem/` with only the named runbooks, Compose files and operator utilities,
including `health_report.py`, `volume_recovery.sh`, `restore.compose.yml`,
`site_acceptance.py`, `site_checks.json` and `soak.py`.
It does not copy extra files, hidden files, databases or runtime configuration
from the operator directory.

Continue in the same shell with the verified `ALDECI_IMAGE` reference.
Use a private location with enough free space and keep the verified archive
unchanged. The check below stops if Docker cannot list images or the tag is
in use. Keep other image writers stopped between the check and load because
Docker can reassign an existing tag.

```sh
set -eu
install_dir=$(mktemp -d "$HOME/aldeci-install.XXXXXXXX")
tar --no-same-owner -xf "$RELEASE" -C "$install_dir"
cd "$install_dir/onprem"
export ALDECI_IMAGE_ARCHIVE="$install_dir/image.tar"
existing=$(docker image ls --all --quiet "${ALDECI_IMAGE:?approved image required}") || exit 1
if [ -n "$existing" ]; then
  echo "Image tag already exists; refusing to replace it." >&2
  exit 1
fi
docker image load -i "$ALDECI_IMAGE_ARCHIVE"
docker image inspect --format '{{.Id}} {{.Os}}/{{.Architecture}}' "$ALDECI_IMAGE"
```

## Confirm the loaded image

Compare the platform with the approved receipt. Some Docker stores display a
manifest or index ID rather than the configuration digest in the receipt.
To check the actual configuration on either kind of store, save the **loaded
tag again** to a fresh file. Do not reuse the original `image.tar`. Set
`APPROVED_RECEIPT` to the path of the independently approved JSON receipt
used for the release check above. Allow room for one more image export.

```sh
set -eu
check_dir=$(mktemp -d "$install_dir/check.XXXXXXXX")
docker image save -o "$check_dir/reloaded.tar" "$ALDECI_IMAGE"
python3 /trusted/package_release.py check-image "$check_dir/reloaded.tar" \
  --receipt "$APPROVED_RECEIPT"
```

Require exit zero before [host setup and launch](README.md). On failure,
stop and investigate the loaded tag, export and approved record. Keep
credentials separate. The read-only check compares the tag, revision, any
OCI revision label, Linux platform and configuration SHA-256. It prints
the matching receipt on success. Its `sha256` field still identifies the
original release tar; the fresh export may have different bytes. This
command neither authenticates the receipt nor replaces `verify`. It reads
the supplied file, not the running Docker daemon.

## Limits and tests

The packager checks the revision tag, any OCI revision label, Linux platform,
production user and entrypoint, and rejects the two runtime credential
variables in the image environment. It does **not** prove the image or kit
came from the stated commit, search file contents or layers for secrets,
authenticate the publisher, validate every layer, or test a Docker load or
service startup. Only package approved, clean release inputs. Checksums
protect against transfer errors; they are not signatures.

Run `python3 tests/test_onprem_package.py -v` at the repository root for the
standalone synthetic archive tests. No daemon, account or network is needed.
