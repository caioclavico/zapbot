#!/usr/bin/env bash
# Daemon auxiliar nativo numa VM GitHub descartável; sem rede externa ou contêiner DinD.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ "${GITHUB_ACTIONS:-}" = true && "${RUNNER_ENVIRONMENT:-}" = github-hosted ]] || {
  echo 'github_hosted_disposable_runner_required' >&2
  exit 1
}
[[ -z "${DOCKER_HOST:-}${DOCKER_CONTEXT:-}" ]] || {
  echo 'unexpected_outer_docker_endpoint' >&2
  exit 1
}
docker image inspect alpine:3.20 >/dev/null 2>&1 || docker pull alpine:3.20
docker build --pull=false -f Dockerfile.a6-ops-tests -t zapbot-a6-ops-tests .
# RUNNER_TEMP fica sob /home nos runners; o namespace troca esse mount.
lab="$(mktemp -d /tmp/a6-ops.XXXXXXXX)"
mkdir "$lab/socket"
printf '{}\n' > "$lab/daemon.json"
inner=(docker -H "unix://$lab/socket/docker.sock")
# Separate private filesystem/network namespaces. Live restore means stopping
# this host process cannot send a stop request to a fixture that needs inspection.
sudo -n unshare --mount --net --propagation private bash -ec '
  cd "$1"
  ip link set lo up
  mount -t tmpfs -o mode=0755 tmpfs /home
  test -r "$1/daemon.json" && test -d "$1/socket" || {
    echo "isolated_daemon_scratch_not_visible" >&2
    exit 1
  }
  mkdir -p /home/caiohclavico/odisseu-recovery/a6-cutover-session-from-core
  exec dockerd --config-file "$1/daemon.json" --host "unix://$1/socket/docker.sock" \
    --data-root "$1/data" --exec-root "$1/exec" --pidfile "$1/daemon.pid" \
    --group "$2" --storage-driver=vfs --bridge=none --iptables=false \
    --ip6tables=false --ip-forward=false --ip-masq=false --live-restore
' a6-native-daemon "$lab" "$(id -gn)" </dev/null >"$lab/daemon.log" 2>&1 &
ready=false
for attempt in $(seq 1 60); do
  if "${inner[@]}" info >/dev/null 2>&1; then ready=true; break; fi
  sleep 1
done
if [[ "$ready" != true ]]; then
  tail -n 60 "$lab/daemon.log" >&2
  exit 1
fi
docker save alpine:3.20 | "${inner[@]}" load >/dev/null
fixture="a6-ops-root-${lab##*.}"
docker volume create "$fixture" >/dev/null
result=0
docker run --pull=never --rm --network none -v "$PWD:/work:ro" -v "$lab/socket:/run/a6-test" \
  -v "$fixture:/fixture" -e DOCKER_HOST=unix:///run/a6-test/docker.sock zapbot-a6-ops-tests \
  sh -ec 'python scripts/test-a6-runtime-materialize.py; python scripts/test-a6-root-backup.py; python scripts/test-a6-admin-backup-client.py; bash scripts/test-a6-admin-privilege-boundary.sh; python scripts/test-a6-real-admin-resume.py; python scripts/test-a6-docker-materialize.py; python scripts/test-a6-operational-window.py; python scripts/test-a6-window-interruptions.py' || result=$?
# The native daemon and its scratch state live only until this CI VM ends.
# Never shut down a daemon or remove any volumes on ambiguous/nonempty state.
if [[ "$result" != 0 ]] || ! remaining="$("${inner[@]}" ps -aq)" || [[ -n "$remaining" ]]; then
  "${inner[@]}" ps -a --format '{{.Names}} {{.Status}}' >&2 || true
  echo 'isolated_fixture_exit_unverified; evidence preserved' >&2
  exit 1
fi
docker volume rm "$fixture" >/dev/null
echo 'PASS: isolated native daemon has no remaining containers'
