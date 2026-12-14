set -euo pipefail
test "$RUNNER_ENVIRONMENT:$GITHUB_EVENT_NAME:$GITHUB_REF" = github-hosted:push:refs/heads/ci/a6-operational-scope-artifact-20261214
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
gcc -Wall -Wextra -Werror -O2 -static "$s/operational-scope-bootstrap.c" -o "$base/docker-scope-bootstrap"
sudo install -m 0555 "$base/docker-scope-bootstrap" "$base/build/rootfs/app/scripts/lib/docker-scope-bootstrap"
sudo test ! -e "$base/build/rootfs/app/dual-scope-probe.cjs"
sudo test -f "$base/build/rootfs/app/target/main.js"
sudo test -f "$base/build/rootfs/app/scripts/lib/release-announcer-guard.cjs"
sudo umoci repack --image "$base/oci:verified" "$base/build"
sudo umoci config --image "$base/oci:verified" --clear=config.entrypoint --clear=config.cmd \
  --config.entrypoint "/app/scripts/lib/docker-scope-bootstrap"
sudo umoci gc --layout "$base/oci"
digest=$(sudo jq -er '.manifests | select(length==1) | .[0].digest' "$base/oci/index.json")
test "$digest" != sha256:9453f3563d7d72f11d80196d22a0d336cd0eb0330ebeedef7bc6c38d93ac9f24
printf '%s\n' "$digest" > evidence/lab-oci-manifest.txt
printf '%s  %s\n' "${digest#sha256:}" "$base/oci/blobs/sha256/${digest#sha256:}" | sudo sha256sum -c -
manifest="$base/oci/blobs/sha256/${digest#sha256:}"
config=$(sudo jq -er '.config.digest' "$manifest")
cfg="$base/oci/blobs/sha256/${config#sha256:}"
printf '%s  %s\n' "${config#sha256:}" "$cfg" | sudo sha256sum -c -
sudo jq -e '.config.User == "1000:1000" and .config.WorkingDir=="/app" and .config.Entrypoint==["/app/scripts/lib/docker-scope-bootstrap"] and ((.config.Cmd // []) == [])' "$cfg" > /dev/null
if strings "$base/docker-scope-bootstrap" | grep -q '/app/dual-scope-probe.cjs'; then exit 21; fi
strings "$base/docker-scope-bootstrap" | grep -F '/app/target/main.js' > /dev/null
sudo sha256sum "$base/build/rootfs/app/target/main.js" "$base/build/rootfs/app/scripts/lib/release-announcer-guard.cjs" "$base/build/rootfs/app/scripts/lib/docker-scope-bootstrap" | awk '{print $1" "$2}' | sed "s|$base/build/rootfs||" > evidence/runtime-files.txt
sudo tar -C "$base/oci" -cf - oci-layout index.json blobs > evidence/reader-operational-candidate.oci.tar
(cd evidence; sha256sum reader-operational-candidate.oci.tar > SHA256SUMS)
jq -n --arg manifest "$digest" --arg configuration "$config" --arg source "sha256:9453f3563d7d72f11d80196d22a0d336cd0eb0330ebeedef7bc6c38d93ac9f24" \
  --arg commit "$GITHUB_SHA" '{role:"scope-reader",manifest:$manifest,config:$configuration,sourceManifest:$source,sourceCommit:$commit,fixtureEntrypoint:false,productionAdmitted:false}' > evidence/identity.json
