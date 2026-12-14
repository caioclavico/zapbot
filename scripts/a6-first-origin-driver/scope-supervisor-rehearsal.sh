set -euo pipefail
test "$RUNNER_ENVIRONMENT:$GITHUB_EVENT_NAME:$GITHUB_REF" = github-hosted:push:refs/heads/ci/a6-persistent-scope-opener-20261214
test "$GITHUB_REPOSITORY" = caioclavico/zapbot
s="$PWD/scripts/a6-first-origin-driver"
p=/usr/local/lib/odisseu-a6/current/guarded
scope=/run/odisseu-release-scope-reader-1a9b909
unit=odisseu-a6-scope-opener.service
test ! -e "$scope"
test ! -e /usr/local/lib/odisseu-a6
test ! -e /etc/systemd/system/"$unit"
mkdir -p evidence
sudo install -d -m 0755 "$p"
sudo install -d -m 0700 -o 1000 -g 1000 "$scope"
sudo install -m 0644 "$s/scope_opener_service.py" "$p/"
sudo install -m 0644 "$s/$unit" /etc/systemd/system/
lock="$(mktemp "$RUNNER_TEMP/a6-opener-lock.XXXXX")"
cleanup(){
 sudo systemctl stop "$unit" || true
 sudo rm -f -- /etc/systemd/system/"$unit"
 sudo systemctl daemon-reload || true
 sudo rm -rf -- /usr/local/lib/odisseu-a6 "$scope"
 rm -f -- "$lock"
}
trap cleanup EXIT
sudo systemd-analyze verify /etc/systemd/system/"$unit"
sudo systemctl daemon-reload
sudo systemctl start "$unit"
sudo --preserve-env=RUNNER_ENVIRONMENT,GITHUB_REPOSITORY,GITHUB_REF A6_OPENER_TEST_LOCK="$lock" \
   /usr/bin/python3 -B "$s/probe-scope-opener-service.py" | tee evidence/persistent-opener.jsonl
