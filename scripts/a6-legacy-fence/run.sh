set -euo pipefail
test "$RUNNER_ENVIRONMENT:$GITHUB_EVENT_NAME:$GITHUB_REF" = github-hosted:push:refs/heads/ci/a6-legacy-fence-20261214
test "$GITHUB_REPOSITORY" = caioclavico/zapbot
s="$PWD/scripts/a6-legacy-fence"
rev=ec0c73ed3d3ca0045322d37bc89b7b05160ea2da
git fetch --no-tags --depth=1 origin "$rev"
git show "$rev:scripts/lib/release-announcer-control.cjs" | cmp - "$s/legacy.cjs"
base="$(mktemp -d /tmp/legacy-fence.XXXXX)"
chmod 0755 "$base"
mkdir -p "$base/disk" "$base/alias" "$base/code" evidence
install -m 0644 "$s/legacy.cjs" "$s/probe.cjs" "$base/code/"
cleanup(){
 if mountpoint -q "$base/alias"; then sudo umount "$base/alias"; fi
 if mountpoint -q "$base/disk"; then
   sudo chattr -i "$base/disk/validated-release/control.json" "$base/disk/validated-release" 2>/dev/null || true
   sudo umount "$base/disk"
 fi
 sudo rm -rf -- "$base"
}
trap cleanup EXIT
truncate -s 80M "$base/fixture.ext4"
mkfs.ext4 -q -F "$base/fixture.ext4"
sudo mount -o loop,nosuid,nodev,noexec "$base/fixture.ext4" "$base/disk"
sudo /usr/bin/python3 -B "$s/fence.py" "$base" "$base/code" "$(command -v node)" | tee evidence/legacy-fence.jsonl
sha256sum "$s/legacy.cjs" > evidence/source-check.txt
