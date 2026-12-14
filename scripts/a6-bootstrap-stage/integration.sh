set -euo pipefail
test "$RUNNER_ENVIRONMENT:$GITHUB_EVENT_NAME:$GITHUB_REF" = github-hosted:push:refs/heads/ci/a6-bootstrap-stage-20261214
test "$GITHUB_REPOSITORY" = caioclavico/zapbot
test -z "$(sudo docker ps -aq)"
base="$(mktemp -d /tmp/a6stage.XXXXX)"
trap 'sudo rm -rf -- "$base"' EXIT
chmod 0755 "$base"
mkdir -p "$base"/{reader,rollback,work,guard,scope,data,auth} evidence
tmp="$base/daemon.json"
if sudo test -f /etc/docker/daemon.json; then sudo cat /etc/docker/daemon.json > "$tmp"; else printf '{}\n' > "$tmp"; fi
jq '.features["containerd-snapshotter"]=true' "$tmp" > "$base/daemon-next.json"
sudo install -m 0644 "$base/daemon-next.json" /etc/docker/daemon.json
sudo systemctl restart docker
sudo docker info --format '{{json .DriverStatus}}' | grep -q 'io.containerd.snapshotter.v1'
fetch(){
 local id="$1" hash="$2" out="$3" file="$4"
 gh api "repos/$GITHUB_REPOSITORY/actions/artifacts/$id/zip" > "$out/input.zip"
 printf '%s  %s\n' "$hash" "$out/input.zip" | sha256sum -c -
 unzip -p "$out/input.zip" "$file" > "$out/role.oci.tar"
 if test "$id" = 16722001258; then
  (cd "$out"; unzip -p input.zip SHA256SUMS | sed "s/reader-operational-candidate.oci.tar/role.oci.tar/g" | sha256sum -c -)
 else
  printf '%s  %s\n' 3b0fb3d9b8d83af5826c2c398af6d14dce4a481fe7002660f5150f7ba4a7dc90 "$out/role.oci.tar" | sha256sum -c -
 fi
 sha256sum "$out/role.oci.tar" | cut -d' ' -f1 > "$out/archive-sha"
 sudo chown root:root "$out/role.oci.tar"; sudo chmod 0444 "$out/role.oci.tar"
 rm -f "$out/input.zip"
}
fetch 16722001258 dcbab2a74c9f1a6a431ccbd5471e744a87c27fc7e544dd6347fbf7e655fb001b "$base/reader" reader-operational-candidate.oci.tar
fetch 16703862033 6dd805ac5121829daa006a541447ba2015d66079c729e773ef4935d66833101d "$base/rollback" node.oci.tar
sudo --preserve-env=RUNNER_ENVIRONMENT,GITHUB_REPOSITORY,GITHUB_REF,PYTHONPATH \
  /usr/bin/python3 -B "$PWD/scripts/a6-bootstrap-stage/test_staged_docker.py" "$base" "$PWD/sealed/ROLE-BINDINGS.json" | tee evidence/stopped-stage.jsonl
