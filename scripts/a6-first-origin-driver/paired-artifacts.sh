set -euo pipefail
test "$RUNNER_ENVIRONMENT:$GITHUB_EVENT_NAME:$GITHUB_REF" = github-hosted:push:refs/heads/ci/a6-exact-operational-pair-20261214
test "$GITHUB_REPOSITORY" = caioclavico/zapbot
test -z "$(sudo docker ps -aq)"
base="$(mktemp -d /tmp/a6pair.XXXXX)"
chmod 0755 "$base"
trap 'sudo rm -rf -- "$base"' EXIT
mkdir -p evidence
export base
tmp="$base/daemon.json"
if sudo test -f /etc/docker/daemon.json; then sudo cat /etc/docker/daemon.json > "$tmp"; else printf '{}\n' > "$tmp"; fi
jq '.features["containerd-snapshotter"]=true' "$tmp" > "$base/daemon-next.json"
sudo install -m 0644 "$base/daemon-next.json" /etc/docker/daemon.json
sudo systemctl restart docker
sudo docker info --format '{{json .DriverStatus}}' | grep -q 'io.containerd.snapshotter.v1'
import_exact() {
 local role="$1" id="$2" ziphash="$3" file="$4" manifest="$5" dir
 dir="$base/$role"
 mkdir -p "$dir/layout"
 gh api "repos/$GITHUB_REPOSITORY/actions/artifacts/$id/zip" > "$dir/archive.zip"
 printf '%s  %s\n' "$ziphash" "$dir/archive.zip" | sha256sum -c -
 unzip -p "$dir/archive.zip" "$file" | tar -xf - -C "$dir/layout"
 jq -e --arg d "$manifest" '.manifests | length==1 and .[0].digest==$d' "$dir/layout/index.json" >/dev/null
 printf '%s  %s\n' "${manifest#sha256:}" "$dir/layout/blobs/sha256/${manifest#sha256:}" | sha256sum -c -
 tag="docker.io/library/a6-pair-$role:exact"
 jq --arg full "$tag" '.manifests[0].annotations["io.containerd.image.name"]=$full|.manifests[0].annotations["org.opencontainers.image.ref.name"]="exact"' "$dir/layout/index.json" > "$dir/index.tmp"
 mv "$dir/index.tmp" "$dir/layout/index.json"
 tar -C "$dir/layout" -cf "$dir/exact.tar" oci-layout index.json blobs
 sudo ctr --namespace moby images import --base-name "docker.io/library/a6-pair-$role" "$dir/exact.tar"
 test "$(sudo ctr --namespace moby images list | awk -v tag="$tag" '$1==tag {print $3}')" = "$manifest"
 sudo docker image inspect "$tag" --format '{{.Id}}' > "$dir/container-id"
 printf '%s\n' "$manifest" > "$dir/manifest"
 rm -rf -- "$dir/layout" "$dir/archive.zip" "$dir/exact.tar"
}
import_exact reader 16722001258 dcbab2a74c9f1a6a431ccbd5471e744a87c27fc7e544dd6347fbf7e655fb001b reader-operational-candidate.oci.tar sha256:03878820d6155e28ae5d822f9e647e51608ea15d46d2364a6b5515146d1674ed
import_exact rollback 16703862033 6dd805ac5121829daa006a541447ba2015d66079c729e773ef4935d66833101d node.oci.tar sha256:c5e3cd1f2a7a29a2c96df4d8eae34c107761754692c7203c49d47d795eb8ac5e
mkdir "$base/static"
printf '#include <unistd.h>\n#include <signal.h>\nstatic void end(int x){(void)x;_exit(0);}\nint main(void){signal(SIGTERM,end);for(;;)pause();}\n' > "$base/fixture.c"
cc -Wall -Werror -O2 -static "$base/fixture.c" -o "$base/static/fixture"
tar -C "$base/static" -cf "$base/synthetic.tar" fixture
for role in source retained; do
 docker import --change "LABEL a6.fixture=$role" --change 'ENTRYPOINT ["/fixture"]' "$base/synthetic.tar" "a6-pair-$role:fixture"
done
sudo --preserve-env=GITHUB_REPOSITORY,GITHUB_REF,RUNNER_ENVIRONMENT unshare --mount --propagation private /usr/bin/python3 -B scripts/a6-first-origin-driver/paired-oci-driver.py "$base" | tee evidence/pair.jsonl
