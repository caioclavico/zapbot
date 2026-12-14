set -euo pipefail
test "$RUNNER_ENVIRONMENT:$GITHUB_EVENT_NAME:$GITHUB_REF" = github-hosted:push:refs/heads/ci/a6-first-origin-driver-20261214
test "$GITHUB_REPOSITORY" = caioclavico/zapbot
test -z "$(docker ps -aq)"
s="$PWD/scripts/a6-first-origin-driver"
base="$(mktemp -d "$RUNNER_TEMP/a6-docker-lifecycle.XXXXX")"
trap 'rm -rf -- "$base"' EXIT
mkdir -p "$base/root" evidence
printf '#include <unistd.h>\nint main(void) { for (;;) pause(); }\n' > "$base/rehearsal.c"
gcc -O2 -Wall -Werror -static "$base/rehearsal.c" -o "$base/root/rehearsal"
tar -C "$base/root" -cf "$base/fixture.tar" rehearsal
for role in source reader rollback retained; do
 docker import --change "LABEL odisseu.fixture.role=$role" --change 'ENTRYPOINT ["/rehearsal"]' \
    "$base/fixture.tar" "a6-native-fixture:$role"
done
sudo --preserve-env=RUNNER_ENVIRONMENT,GITHUB_REPOSITORY,GITHUB_REF /usr/bin/python3 -B "$s/docker-driver-integration.py" | tee evidence/docker-lifecycle.jsonl
