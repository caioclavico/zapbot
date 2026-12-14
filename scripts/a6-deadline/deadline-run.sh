set -euo pipefail
test "$RUNNER_ENVIRONMENT:$GITHUB_EVENT_NAME:$GITHUB_REF" = github-hosted:push:refs/heads/ci/a6-reader-deadline-exact-20261214
test "$GITHUB_REPOSITORY" = caioclavico/zapbot
test -z "$(sudo docker ps -aq)"
B="$(mktemp -d /tmp/a6-deadline.XXXXX)"
trap 'sudo rm -rf -- "$B"' EXIT
mkdir -p "$B/old" "$B/new" evidence
gh api "repos/$GITHUB_REPOSITORY/actions/artifacts/16722001258/zip" > "$B/old.zip"
printf '%s  %s\n' dcbab2a74c9f1a6a431ccbd5471e744a87c27fc7e544dd6347fbf7e655fb001b "$B/old.zip" | sha256sum -c -
unzip -p "$B/old.zip" reader-operational-candidate.oci.tar > "$B/old.tar"
printf '%s  %s\n' 75b6560813f7c4492c652728d0dbc1d620d333c99ca9e4c92903afcddba6736b "$B/old.tar" | sha256sum -c -
tar -xf "$B/old.tar" -C "$B/old"
jq -e '.manifests|length==1 and .[0].digest=="sha256:03878820d6155e28ae5d822f9e647e51608ea15d46d2364a6b5515146d1674ed"' "$B/old/index.json"
cp -al "$B/old/." "$B/new/"
jq '.manifests[0].annotations["org.opencontainers.image.ref.name"]="verified"' "$B/new/index.json" > "$B/index.tmp"
mv "$B/index.tmp" "$B/new/index.json"
sudo apt-get -qq update && sudo apt-get -qq install -y umoci
sudo umoci unpack --image "$B/new:verified" "$B/fs"
gcc -Wall -Wextra -Werror -O2 -static scripts/a6-dual-peer-proof/operational-scope-bootstrap.c -o "$B/bootstrap"
sudo install -m 0555 "$B/bootstrap" "$B/fs/rootfs/app/scripts/lib/docker-scope-bootstrap"
sudo umoci repack --image "$B/new:verified" "$B/fs"
sudo umoci gc --layout "$B/new"
phase() {
  local dir=$1 tag=$2
  sudo jq --arg t "$tag" '.manifests[0].annotations={"io.containerd.image.name":("docker.io/library/"+$t+":exact"),"org.opencontainers.image.ref.name":"exact"}' "$dir/index.json" > "$B/index.tmp"
  sudo mv "$B/index.tmp" "$dir/index.json"
}
phase "$B/old" a6-deadline-old
phase "$B/new" a6-deadline-new
mode="$B/daemon.json"
if sudo test -f /etc/docker/daemon.json; then sudo cat /etc/docker/daemon.json > "$mode"; else printf '{}\n' > "$mode"; fi
jq '.features["containerd-snapshotter"]=true' "$mode" > "$B/daemon-next.json"
sudo install -m 0644 "$B/daemon-next.json" /etc/docker/daemon.json
sudo systemctl restart docker
for x in old new; do
 sudo tar -C "$B/$x" -cf "$B/$x-export.tar" oci-layout index.json blobs
 sudo ctr --namespace moby images import --base-name "docker.io/library/a6-deadline-$x" "$B/$x-export.tar"
done
old=$(sudo jq -r '.manifests[0].digest' "$B/old/index.json")
new=$(sudo jq -r '.manifests[0].digest' "$B/new/index.json")
test "$old" != "$new"
sudo ctr --namespace moby images list | grep -F "docker.io/library/a6-deadline-old:exact" | grep -F "$old"
sudo ctr --namespace moby images list | grep -F "docker.io/library/a6-deadline-new:exact" | grep -F "$new"
sudo python3 -B scripts/a6-deadline/deadline-test.py a6-deadline-old:exact a6-deadline-new:exact | tee evidence/deadline-proof.txt
sudo cp "$B/new-export.tar" evidence/reader-deadline-exact.oci.tar
sudo chmod 0644 evidence/reader-deadline-exact.oci.tar
printf '%s\n' "$new" > evidence/new-oci-manifest.txt
(cd evidence; sha256sum reader-deadline-exact.oci.tar > SHA256SUMS)
