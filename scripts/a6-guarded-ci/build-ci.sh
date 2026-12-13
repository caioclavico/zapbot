set -euo pipefail
test "$RUNNER_ENVIRONMENT:$GITHUB_EVENT_NAME:$GITHUB_REF" = github-hosted:push:refs/heads/ci/a6-guarded-artifacts-20261213
test -z "${DOCKER_HOST-}${DOCKER_CONTEXT-}"
test "$(git -C source rev-parse HEAD)" = "$SOURCE_SHA"
test "$(git -C ci rev-parse HEAD)" = "$GITHUB_SHA"
scripts="$PWD/ci/scripts/a6-guarded-ci"
short=${SOURCE_REV:0:7}
if [[ "$ROLE" == scope-reader ]]; then
  test "$(git -C reader rev-parse HEAD)" = "$SOURCE_REV"
  git -C reader diff --binary 028745d96c06dacf9088a1481a69c4cd099d43e0 "$SOURCE_REV" -- src/zapbot/core.cljs scripts/lib/release-scope-reader.cjs > "$RUNNER_TEMP/scope.patch"
  test -s "$RUNNER_TEMP/scope.patch"
  git -C source apply --index "$RUNNER_TEMP/scope.patch"
fi
for mod in release-announcer-control release-announcer-guard; do
  cp "$scripts/$mod.cjs" "source/scripts/lib/$mod.cjs"
done
cp "$scripts/$short-ingress.cjs" source/scripts/lib/release-intent-ingress.cjs
cat >> source/Dockerfile <<'DOCKER'
RUN test -x /usr/bin/flock && node --check scripts/lib/release-announcer-guard.cjs && node --check scripts/lib/release-intent-ingress.cjs
DOCKER
mkdir evidence
sudo apt-get -qq update
sudo apt-get -qq install -y umoci
docker buildx create --name a6-guarded-builder --driver docker-container
docker buildx build --builder a6-guarded-builder --platform linux/amd64 --no-cache \
  --provenance=false --sbom=false --label "org.opencontainers.image.revision=$SOURCE_REV" \
  --label "io.odisseu.guard.source=$GITHUB_SHA" --label "io.odisseu.guard.role=$ROLE" \
  --output "type=oci,dest=$PWD/evidence/node.oci.tar" -f source/Dockerfile source
base="$RUNNER_TEMP/$short-image"
mkdir -p "$base/oci"
tar -xf evidence/node.oci.tar -C "$base/oci"
python3 - "$base/oci" "$ROLE" "$SOURCE_REV" "$GITHUB_SHA" > evidence/identity.json <<'PY'
import hashlib,json,sys
from pathlib import Path
root,role,revision,build = Path(sys.argv[1]), *sys.argv[2:]
index=json.loads((root/"index.json").read_bytes())
assert len(index["manifests"]) == 1
desc=index["manifests"][0]
def read(item):
    algo,key=item["digest"].split(":")
    assert algo == "sha256" and len(key) == 64 and key.isalnum()
    path=root/"blobs"/algo/key
    with path.open("rb") as f: checksum=hashlib.file_digest(f, "sha256").hexdigest()
    assert path.stat().st_size == item["size"] and checksum==key
    return path
manifest=json.loads(read(desc).read_bytes())
assert desc["mediaType"]=="application/vnd.oci.image.manifest.v1+json"
config=json.loads(read(manifest["config"]).read_bytes())
assert config["os"]=="linux" and config["architecture"]=="amd64" and config["config"]["User"]=="1000:1000"
labels=config["config"]["Labels"]
assert (labels["org.opencontainers.image.revision"],labels["io.odisseu.guard.source"],labels["io.odisseu.guard.role"])==(revision,build,role)
for layer in manifest["layers"]: read(layer)
desc.setdefault("annotations",{})["org.opencontainers.image.ref.name"]="verified"
(root/"index.json").write_text(json.dumps(index))
print(json.dumps(dict(role=role,revision=revision,build=build,manifest=desc["digest"],config=manifest["config"]["digest"]),sort_keys=True))
PY
sudo umoci unpack --image "$base/oci:verified" "$base/unpacked"
ln -s unpacked/rootfs "$base/root"
lib="$base/root/app/scripts/lib"
sudo cmp "$scripts/release-announcer-guard.cjs" "$lib/release-announcer-guard.cjs"
sudo cmp "$scripts/release-announcer-control.cjs" "$lib/release-announcer-control.cjs"
sudo cmp "$scripts/$short-ingress.cjs" "$lib/release-intent-ingress.cjs"
if [[ "$ROLE" == scope-reader ]]; then
  sudo test -f "$lib/release-scope-reader.cjs"
  sudo grep -Fq release-scope-reader.cjs "$base/root/app/target/main.js"
fi
host_guard="$(mktemp -d "$RUNNER_TEMP/a6-durable.XXXXXX")"
case "$(stat -f -c %T "$host_guard")" in tmpfs|ramfs) exit 1;; esac
sudo chown root:root "$host_guard"
sudo chmod 0755 "$host_guard"
node_guard="$base/unpacked/rootfs/run/odisseu-announcer-guard"
sudo mkdir -p "$node_guard"
sudo mount --bind "$host_guard" "$node_guard"
trap 'sudo umount "$node_guard"' EXIT
(
 cd "$RUNNER_TEMP"
 sudo env A6_CI_HOST_GUARD="$host_guard" python3 -B "$scripts/verify.py" "$short"
) | tee evidence/routes.log
sudo cmp -s /dev/null evidence/routes.log && exit 1
(cd evidence && sha256sum node.oci.tar identity.json routes.log > SHA256SUMS)
