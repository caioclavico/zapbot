set -euo pipefail
test "$RUNNER_ENVIRONMENT:$GITHUB_EVENT_NAME:$GITHUB_REF" = github-hosted:push:refs/heads/ci/a6-guarded-profile-20261213
test "$GITHUB_REPOSITORY" = caioclavico/zapbot
test -z "${DOCKER_HOST-}${DOCKER_CONTEXT-}"
s="$PWD/scripts/a6-guarded-coupled"
base="$RUNNER_TEMP/coupled-root"
mkdir -p "$base" evidence
for attempt in $(seq 1 120); do
  run="$(gh api "repos/$GITHUB_REPOSITORY/actions/runs/$IMAGE_RUN")"
  jq -e --arg sha "$IMAGE_SHA" '.head_sha==$sha and .event=="push" and .head_branch=="ci/a6-guarded-artifacts-20261213"' <<<"$run" >/dev/null
  if [[ "$(jq -r .status <<<"$run")" == completed ]]; then break; fi
  sleep 15
done
jq -e '.status=="completed" and .conclusion=="success"' <<<"$run" >/dev/null
sudo apt-get -qq update
sudo apt-get -qq install -y umoci
listing="$(gh api "repos/$GITHUB_REPOSITORY/actions/runs/$IMAGE_RUN/artifacts?per_page=40")"
for role in candidate active-replacement rollback-variant scope-reader; do
  row="$(jq -ce --arg name "a6-guarded-$role-$IMAGE_SHA" '[.artifacts[] | select(.name==$name and .expired==false)] | select(length==1) | .[0]' <<<"$listing")"
  id="$(jq -er '.id | select(type=="number" and .>0)' <<<"$row")"
  hash="$(jq -er '.digest | select(test("^sha256:[0-9a-f]{64}$")) | ltrimstr("sha256:")' <<<"$row")"
  out="$base/$role"
  mkdir -p "$out"
  gh api "repos/$GITHUB_REPOSITORY/actions/artifacts/$id/zip" > "$out/artifact.zip"
  printf '%s  %s\n' "$hash" "$out/artifact.zip" | sha256sum -c -
  unzip -q "$out/artifact.zip" -d "$out"
  rm "$out/artifact.zip"
  (cd "$out" && sha256sum --strict -c SHA256SUMS)
  printf '%s\n' "$id" > "$out/artifact.id"
  mkdir "$out/oci"
  tar -xf "$out/node.oci.tar" -C "$out/oci"
  jq '.manifests[0].annotations["org.opencontainers.image.ref.name"]="verified"' "$out/oci/index.json" > "$out/index.new"
  mv "$out/index.new" "$out/oci/index.json"
  sudo umoci unpack --image "$out/oci:verified" "$out/bundle"
  sudo mv "$out/bundle/rootfs" "$out/rootfs"
  sudo rm -r "$out/oci"
done
sudo python3 -B "$s/host_crossproof.py" "$base" "$RUNNER_TEMP" | tee evidence/shared-inodes.jsonl
# This is the read-only host guard entry and the same compatibility sources and replay code.
# No install entrypoint, service unit, sudoers or credentials are packaged.
tar --sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner -cf "$base/host-guard-source.tar" \
  -C "$s" host_guard.py host_crossproof.py entry-candidate
cp "$base/host-guard-source.tar" evidence/
(cd evidence && sha256sum host-guard-source.tar shared-inodes.jsonl > SHA256SUMS)
