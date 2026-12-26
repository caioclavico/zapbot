#!/usr/bin/env bash
# Hosted disposable synthetic CI ONLY. Never invoke protected host launcher.
set -euo pipefail
umask 077
[[ ${GITHUB_ACTIONS:-} == true && ${RUNNER_ENVIRONMENT:-} == github-hosted && ${RUNNER_OS:-} == Linux && ${CI:-} == true && $(uname -m) == x86_64 ]]
[[ ${GITHUB_RUN_ID:-} =~ ^[0-9]+$ && ${GITHUB_RUN_ATTEMPT:-} =~ ^[0-9]+$ && ${GITHUB_EVENT_NAME:-} =~ ^(push|pull_request)$ ]]
[[ $PWD == "$(realpath "$GITHUB_WORKSPACE")" && "$RUNNER_TEMP" == "$(realpath "$RUNNER_TEMP")" ]]
for name in $(compgen -e); do case "$name" in DOCKER_*|COMPOSE_*) exit 2;; esac; done
[[ $(docker context show) == default && $(docker context inspect default --format '{{.Endpoints.docker.Host}}') == unix:///var/run/docker.sock ]]
export DOCKER_CONTEXT=default
root=$PWD/deploy/contabo-datomic-pro
project="odisseu-ci-rehearsal-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}"
compose=(docker compose --env-file /dev/null --project-name "$project" --project-directory "$root" -f "$root/compose.yaml" --profile rehearsal-target)
[[ -z $(docker ps -aq --filter "label=com.docker.compose.project=$project") && -z $(docker volume ls -q --filter "label=com.docker.compose.project=$project") && -z $(docker network ls -q --filter "label=com.docker.compose.project=$project") ]]
target=/opt/odisseu-contabo-rehearsal
[[ ! -e "$target" && ! -L "$target" && ! -e "$root/.build" ]]
# No private host credentials or data: fresh random test secrets, isolated
# ephemeral runner. Do not copy anything from an existing project.
sudo env PYTHONDONTWRITEBYTECODE=1 "$RUNNER_TEMP/rehearsal-target-venv/bin/python" -B - "$root/rehearsal-target" "$target" <<'PY'
import os,sys,uuid
from pathlib import Path
sys.path.insert(0,sys.argv[1])
import provision_target as p
os.umask(0o077)
root=Path(sys.argv[2]);root.mkdir(mode=0o700)
private=root/"private";private.mkdir(mode=0o700)
p.create_secrets(private,{"attempt":str(uuid.uuid4()),"sender_sha256":"a"*64})
p.write_private(private,"admission",b"REHEARSAL_TARGET_EXACT_ADMISSION_V1\n")
os.chmod(private/"admission",0o444)
PY
# Exact pinned artifact/image used in existing Pro CI; build only, not staging.
cd "$root"
./prepare-build.sh
"${compose[@]}" build transactor
docker pull 'postgres:17.12-bookworm@sha256:c971265bf9c7e0a53d124a8d1d08ec8ced4d51476eba8ae119301a925f8b83f5' >/dev/null
stage=$(mktemp -d "$RUNNER_TEMP/rehearsal-genesis.XXXXXXXX")
finish(){ local rc=$?; trap - EXIT; "${compose[@]}" down --volumes >/dev/null 2>&1 || :; exit "$rc"; }
trap finish EXIT
create() {
  local serv=$1 id
  "${compose[@]}" up --no-start --no-deps --no-recreate --no-build --pull never "$serv" >/dev/null
  id=$("${compose[@]}" ps -a -q "$serv")
  [[ $id =~ ^[a-f0-9]{64}$ && $(docker inspect -f '{{.State.Status}}' "$id") == created ]]
  [[ $(docker inspect -f '{{index .Config.Labels "com.docker.compose.project"}}' "$id") == "$project" ]]
  echo "$id"
}
pg=$(create rehearsal-postgres);docker start "$pg" >/dev/null
for i in $(seq 1 90); do
  if [[ $(docker inspect -f '{{.State.Health.Status}}' "$pg") == healthy ]]; then break; fi
  sleep 2
done
[[ $(docker inspect -f '{{.State.Health.Status}}' "$pg") == healthy ]]
tx=$(create rehearsal-transactor);docker start "$tx" >/dev/null
job(){
  local serv=$1 id
  id=$(create "$serv");docker start "$id" >/dev/null
  [[ $(timeout 240 docker wait "$id") == 0 && $(docker inspect -f '{{.State.Status}} {{.State.OOMKilled}} {{.State.ExitCode}}' "$id") == 'exited false 0' ]]
  docker logs "$id" 2>&1 | grep -E '^REHEARSAL_GENESIS [A-Za-z0-9._:-]+ [A-Za-z0-9._:-]+ [0-9]+ [a-f0-9]{64} 272 0$' > "$stage/$serv.txt"
}
job rehearsal-bootstrap
job rehearsal-verify
"$RUNNER_TEMP/rehearsal-target-venv/bin/python" -B - "$root/rehearsal-target" "$stage" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
import provision_target as p
root=Path(sys.argv[2])
a=p.parse_genesis((root/"rehearsal-bootstrap.txt").read_text())
b=p.parse_genesis((root/"rehearsal-verify.txt").read_text())
assert a==b and len(a)==2
print("SYNTHETIC_REHEARSAL_TWO_NATIVE_GENESIS_PASS")
PY
[[ $(docker inspect -f '{{.State.Health.Status}}' "$pg") == healthy && $(docker inspect -f '{{.State.Running}}' "$tx") == true ]]
# No peer/session/runtime service started; only current disposable project.
[[ -z $("${compose[@]}" ps -a -q rehearsal-peer) ]]
