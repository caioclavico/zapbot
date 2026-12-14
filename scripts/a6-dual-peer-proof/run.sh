set -euo pipefail
test "$RUNNER_ENVIRONMENT:$GITHUB_EVENT_NAME:$GITHUB_REF" = github-hosted:push:refs/heads/ci/a6-dual-peer-proof-20261214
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
sudo umoci repack --image "$base/oci:verified" "$base/build"
digest=$(sudo jq -er '.manifests | select(length==1) | .[0].digest' "$base/oci/index.json")
test "$digest" != sha256:9453f3563d7d72f11d80196d22a0d336cd0eb0330ebeedef7bc6c38d93ac9f24
printf '%s\n' "$digest" > evidence/lab-oci-manifest.txt
printf '%s  %s\n' "${digest#sha256:}" "$base/oci/blobs/sha256/${digest#sha256:}" | sudo sha256sum -c -
sudo umoci unpack --image "$base/oci:verified" "$base/exact"
root="$base/exact/rootfs"
scope="$root/run/odisseu-release-scope-reader"
key="$root/run/secrets/odisseu-release-scope-reader.key"
sudo mkdir -p "$scope" "$(dirname "$key")" "$root/dev"
sudo touch "$key" "$root/dev/null"
sudo mount --bind /dev/null "$root/dev/null"
truncate -s 32 "$base/key.fixture"
sudo chown 1000:1000 "$base/scope" "$base/key.fixture"
sudo chmod 0700 "$base/scope"
sudo chmod 0400 "$base/key.fixture"
sudo cp "$s/probe.cjs" "$root/app/dual-scope-probe.cjs"
sudo mount --bind "$base/key.fixture" "$key"
sudo mount -o remount,bind,ro "$key"
sudo mount --bind "$base/scope" "$scope"
trap 'sudo umount "$scope"; sudo umount "$key"; sudo umount "$root/dev/null"; sudo rm -rf -- "$base"' EXIT
findmnt -rn -M "$key" -o OPTIONS | tr ',' '\n' | grep -qx ro
sudo unshare --net -- /usr/bin/python3 -B "$s/probe.py" "$root" "$base/scope" | tee evidence/cases.jsonl
