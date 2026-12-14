set -euo pipefail
test "$RUNNER_ENVIRONMENT:$GITHUB_EVENT_NAME:$GITHUB_REF" = github-hosted:push:refs/heads/ci/a6-integrated-transition-20261214
test "$GITHUB_REPOSITORY" = caioclavico/zapbot
s="$PWD/scripts/a6-dual-peer-proof"
base="$(mktemp -d "/tmp/reader-dual.XXXXX")"
trap 'sudo rm -rf -- "$base"' EXIT
mkdir -p evidence "$base/oci" "$base/scope"
gh api "repos/$GITHUB_REPOSITORY/actions/artifacts/16704590003/zip" > "$base/reader.zip"
(cd "$base"; echo 'eaf635f8ef4dc21228ab6a30b32db0e641d679c0a906b2a9e3cc459cf2fcc644  reader.zip' | sha256sum -c -; unzip -q reader.zip; echo 'db3b50949c842ee129fdce0725bacd47ecb1216ffc53b6d15eca06f16bd451ad  node.oci.tar' | sha256sum -c -)
tar -xf "$base/node.oci.tar" -C "$base/oci"
jq -e '.manifests|length==1 and .[0].digest=="sha256:9453f3563d7d72f11d80196d22a0d336cd0eb0330ebeedef7bc6c38d93ac9f24"' "$base/oci/index.json" >/dev/null
jq '.manifests[0].annotations["org.opencontainers.image.ref.name"]="verified"' "$base/oci/index.json" > "$base/index.new"
mv "$base/index.new" "$base/oci/index.json"
sudo apt-get -qq update && sudo apt-get -qq install -y umoci libnode-dev
sudo umoci unpack --image "$base/oci:verified" "$base/build"
gcc -Wall -Wextra -Werror -O2 -static "$s/verify-scope-fd.c" -o "$base/verify-scope-fd"
gcc -Wall -Wextra -Werror -O2 -fPIC -shared -I/usr/include/node "$s/scope-accept-fd.c" -o "$base/scope-accept-fd.node"
sudo install -m 0555 "$base/scope-accept-fd.node" "$base/build/rootfs/app/scripts/lib/scope-accept-fd.node"
sudo install -m 0555 "$base/verify-scope-fd" "$base/build/rootfs/app/scripts/lib/verify-scope-fd"
sudo install -m 0644 "$s/release-scope-reader.cjs" "$base/build/rootfs/app/scripts/lib/release-scope-reader.cjs"
gcc -Wall -Wextra -Werror -O2 -static "$s/docker-scope-bootstrap.c" -o "$base/docker-scope-bootstrap"
sudo install -m 0555 "$base/docker-scope-bootstrap" "$base/build/rootfs/app/scripts/lib/docker-scope-bootstrap"
sudo install -m 0444 "$s/probe.cjs" "$base/build/rootfs/app/dual-scope-probe.cjs"
sudo umoci repack --image "$base/oci:verified" "$base/build"
digest=$(sudo jq -er '.manifests | select(length==1) | .[0].digest' "$base/oci/index.json")
test "$digest" != sha256:9453f3563d7d72f11d80196d22a0d336cd0eb0330ebeedef7bc6c38d93ac9f24
printf '%s\n' "$digest" > evidence/lab-oci-manifest.txt
printf '%s  %s\n' "${digest#sha256:}" "$base/oci/blobs/sha256/${digest#sha256:}" | sudo sha256sum -c -
scope=/run/odisseu-release-scope-reader
sudo test ! -e "$scope"
sudo install -d -m 0700 -o 1000 -g 1000 "$scope"
trap 'sudo rm -f -- "$scope/announcement-scope.sock" "$scope/handoff.sock"; sudo rmdir -- "$scope"; sudo rm -rf -- "$base"' EXIT
truncate -s 32 "$base/key.fixture"
sudo chown 1000:1000 "$base/key.fixture"
sudo chmod 0400 "$base/key.fixture"
manifest="$base/oci/blobs/sha256/${digest#sha256:}"
config=$(sudo jq -er '.config.digest' "$manifest")
# Only this disposable GitHub-hosted runner changes storage mode.
test -z "$(sudo docker ps -aq)"
tmp="$base/daemon.json"
if sudo test -f /etc/docker/daemon.json; then sudo cat /etc/docker/daemon.json > "$tmp"; else printf '{}\n' > "$tmp"; fi
jq '.features["containerd-snapshotter"]=true' "$tmp" > "$base/daemon-next.json"
sudo install -m 0644 "$base/daemon-next.json" /etc/docker/daemon.json
sudo systemctl restart docker
sudo docker info --format '{{json .DriverStatus}}' | grep -q 'io.containerd.snapshotter.v1'
tag=docker.io/library/odisseu-a6-docker-fd-lab:fixture
sudo jq --arg tag "$tag" '.manifests[0].annotations["io.containerd.image.name"]=$tag | .manifests[0].annotations["org.opencontainers.image.ref.name"]="fixture"' "$base/oci/index.json" > "$base/index.for-import"
sudo install -m 0644 "$base/index.for-import" "$base/oci/index.json"
sudo tar -C "$base/oci" -cf "$base/oci-exact.tar" oci-layout index.json blobs
sudo ctr --namespace moby images import --base-name docker.io/library/odisseu-a6-docker-fd-lab "$base/oci-exact.tar"
test "$(sudo ctr --namespace moby images list | awk -v tag="$tag" '$1==tag {print $3}')" = "$digest"
printf '%s  -\n' "${digest#sha256:}" > "$base/manifest.check"
printf '%s  -\n' "${config#sha256:}" > "$base/config.check"
sudo ctr --namespace moby content get "$digest" | sha256sum -c "$base/manifest.check"
sudo ctr --namespace moby content get "$config" | sha256sum -c "$base/config.check"
actual=$(sudo docker image inspect "$tag" --format '{{.Id}}')
if test "$actual" != "$digest" && test "$actual" != "$config"; then
 printf 'Identity outside verified descriptor chain: %s\n' "$actual" >&2
 exit 23
fi
printf '%s\n' "$config" > evidence/oci-config.txt
legacy="$PWD/scripts/a6-legacy-fence"
mkdir -p "$base/legacy-disk" "$base/legacy-alias" "$base/legacy-code"
chmod 0755 "$base"
install -m 0644 "$legacy/legacy.cjs" "$legacy/integrated-probe.cjs" "$base/legacy-code/"
mv "$base/legacy-code/integrated-probe.cjs" "$base/legacy-code/probe.cjs"
truncate -s 80M "$base/legacy.ext4"
mkfs.ext4 -q -F "$base/legacy.ext4"
sudo mount -o loop,nosuid,nodev,noexec "$base/legacy.ext4" "$base/legacy-disk"
cleanup_all(){
 sudo umount "$base/legacy-alias" 2>/dev/null || true
 sudo chattr -i "$base/legacy-disk/validated-release/control.json" "$base/legacy-disk/validated-release" 2>/dev/null || true
 sudo umount "$base/legacy-disk" 2>/dev/null || true
 sudo rm -f -- "$scope/announcement-scope.sock" "$scope/handoff.sock"
 sudo rmdir -- "$scope" || true
 sudo rm -rf -- "$base"
}
trap cleanup_all EXIT
sudo install -d -m 0700 -o 1000 -g 1000 "$base/legacy-disk/validated-release"
sudo install -d -m 0700 "$base/legacy-disk/guard"
sudo install -m 0600 /dev/null "$base/legacy-disk/guard/announcer-resume.lock"
sudo mount --bind "$base/legacy-disk/validated-release" "$base/legacy-alias"
rev=ec0c73ed3d3ca0045322d37bc89b7b05160ea2da
git fetch --no-tags --depth=1 origin "$rev"
git show "$rev:scripts/lib/release-announcer-control.cjs" | cmp - "$base/legacy-code/legacy.cjs"
sudo A6_LAB_ARTIFACT_MANIFEST="$digest" /usr/bin/python3 -B "$legacy/integrated-transition.py" \
  "$base/legacy-disk/validated-release" "$base/legacy-alias" "$base/legacy-code" "$base/legacy-disk/guard" \
  "$(command -v node)" "$s/docker-probe.py" "$tag" "$base/key.fixture" "$actual" "$digest" | tee evidence/integrated-transition.jsonl
