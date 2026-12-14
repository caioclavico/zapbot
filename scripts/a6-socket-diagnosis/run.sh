set -euo pipefail
test "$RUNNER_ENVIRONMENT:$GITHUB_EVENT_NAME:$GITHUB_REF" = github-hosted:push:refs/heads/ci/a6-socket-readonly-diagnosis-20261214
test "$GITHUB_REPOSITORY" = caioclavico/zapbot
s="$PWD/scripts/a6-socket-diagnosis"
base="$(mktemp -d "$RUNNER_TEMP/reader-ro.XXXXX")"
mkdir -p evidence "$base/oci" "$base/scope"
manifest=9453f3563d7d72f11d80196d22a0d336cd0eb0330ebeedef7bc6c38d93ac9f24
url="repos/$GITHUB_REPOSITORY/actions/artifacts/16704590003/zip"
gh api "$url" > "$base/reader.zip"
(cd "$base"; echo 'eaf635f8ef4dc21228ab6a30b32db0e641d679c0a906b2a9e3cc459cf2fcc644  reader.zip' | sha256sum -c -; unzip -q reader.zip; echo 'db3b50949c842ee129fdce0725bacd47ecb1216ffc53b6d15eca06f16bd451ad  node.oci.tar' | sha256sum -c -)
tar -xf "$base/node.oci.tar" -C "$base/oci"
jq -e --arg k "sha256:$manifest" '.manifests|length==1 and .[0].digest==$k' "$base/oci/index.json" >/dev/null
(cd "$base/oci/blobs/sha256"; printf '%s  %s\n' "$manifest" "$manifest"|sha256sum -c -)
jq '.manifests[0].annotations["org.opencontainers.image.ref.name"]="verified"' "$base/oci/index.json" > "$base/index.new"
mv "$base/index.new" "$base/oci/index.json"
sudo apt-get -qq update
sudo apt-get -qq install -y umoci
sudo umoci unpack --image "$base/oci:verified" "$base/bundle"
root="$base/bundle/rootfs"
scope="$root/run/odisseu-release-scope-reader"
key="$root/run/secrets/odisseu-release-scope-reader.key"
sudo mkdir -p "$scope" "$(dirname "$key")"
sudo touch "$key"
# Local fixture only; this is not an enrolled key and cannot authorize any action.
truncate -s 32 "$base/key.fixture"
sudo chown 1000:1000 "$base/scope" "$base/key.fixture"
sudo chmod 0700 "$base/scope"
sudo chmod 0400 "$base/key.fixture"
sudo cp "$s/probe.cjs" "$root/app/socket-probe.cjs"
sudo cp "$s/hold-listener.cjs" "$root/app/hold-listener.cjs"
sudo sha256sum "$root/app/scripts/lib/release-scope-reader.cjs" | tee evidence/module-sha256.txt
sudo mount --bind "$base/key.fixture" "$key"
sudo mount -o remount,bind,ro "$key"
sudo mount --bind "$base/scope" "$scope"
trap 'sudo umount "$scope"; sudo umount "$key"' EXIT
# Same fixed image, only differing disposable mount modes. Never a deploy recipe.
sudo mount -o remount,bind,ro "$scope"
findmnt -rn -M "$scope" -o OPTIONS | tr ',' '\n' | grep -qx ro
findmnt -rn -M "$key" -o OPTIONS | tr ',' '\n' | grep -qx ro
as_node='import os,sys; os.chroot(sys.argv[1]); os.chdir("/"); os.setgroups([]); os.setgid(1000); os.setuid(1000); os.execv(sys.argv[2],sys.argv[2:])'
run_node(){ sudo unshare --net -- /usr/bin/python3 -I -c "$as_node" "$root" /usr/local/bin/node "$@"; }
run_node /app/socket-probe.cjs ro | tee evidence/socket-readonly.jsonl
sudo mount -o remount,bind,rw "$scope"
findmnt -rn -M "$scope" -o OPTIONS | tr ',' '\n' | grep -qx rw
run_node /app/socket-probe.cjs rw-control | tee -a evidence/socket-readonly.jsonl
# The matched positive control above creates and removes only a disposable socket.
sudo test ! -e "$base/scope/announcement-scope.sock"
printf '%s\n' "$manifest" > evidence/reader-manifest-sha256.txt
(cd evidence; sha256sum *.txt *.jsonl > SHA256SUMS)
