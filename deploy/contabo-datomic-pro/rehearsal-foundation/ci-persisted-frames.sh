#!/usr/bin/env bash
# ONLY on hosted disposable CI runner. No actual deploy/prod storage or source.
set -euo pipefail
umask 077
mode=${1:-v1}
[[ $# -le 1 && ( $mode == v1 || $mode == v2 || $mode == scaled ) ]]
[[ ${GITHUB_ACTIONS:-} == true && ${RUNNER_ENVIRONMENT:-} == github-hosted && ${RUNNER_OS:-} == Linux && ${CI:-} == true && $(uname -m) == x86_64 ]]
[[ ${GITHUB_RUN_ID:-} =~ ^[0-9]+$ && ${GITHUB_RUN_ATTEMPT:-} =~ ^[0-9]+$ ]]
[[ ${GITHUB_EVENT_NAME:-} == pull_request || ${GITHUB_EVENT_NAME:-} == push ]]
root=$PWD
[[ -f "$root/deploy/contabo-datomic-pro/compose.yaml" && $(realpath "$RUNNER_TEMP") == "$RUNNER_TEMP" && "$RUNNER_TEMP" = /* ]]
for name in $(compgen -e); do
  case "$name" in DOCKER_*|COMPOSE_*) exit 2;; esac
done
[[ $(docker context show) == default && $(docker context inspect default --format '{{.Endpoints.docker.Host}}') == unix:///var/run/docker.sock ]]
export DOCKER_CONTEXT=default
stage=$(mktemp -d "$RUNNER_TEMP/framed-sql.XXXXXXXX")
project="odisseu-ci-framed-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}"
compose=(docker compose --env-file /dev/null -p "$project" --project-directory "$root/deploy/contabo-datomic-pro" -f "$root/deploy/contabo-datomic-pro/compose.yaml")
# A fresh hosted-runner project, never an existing project/volume.
existing=$(docker ps -aq --filter "label=com.docker.compose.project=$project")
[[ -z $existing ]]
existing=$(docker volume ls -q --filter "label=com.docker.compose.project=$project")
[[ -z $existing ]]
existing=$(docker network ls -q --filter "label=com.docker.compose.project=$project")
[[ -z $existing ]]
jobids=()
finish() {
  local rc=$?
  trap - EXIT
  for id in "${jobids[@]}"; do docker rm -f "$id" >/dev/null 2>&1 || :; done
  "${compose[@]}" down --volumes >/dev/null 2>&1 || : # disposable GitHub runner only
  exit "$rc"
}
trap finish EXIT
mkdir -m700 "$stage/input" "$stage/output" "$stage/journal-negative"
clojure -J-Xmx256m -M deploy/contabo-datomic-pro/rehearsal-foundation/test_persisted_frames.clj journal-test "$stage/journal-negative" "$(id -u)"
if [[ $mode == v1 ]]; then
  clojure -J-Xmx1024m -M deploy/contabo-datomic-pro/rehearsal-foundation/test_persisted_frames.clj generate "$stage/input" "$(id -u)" > "$stage/input/metadata.txt"
  "$RUNNER_TEMP/rehearsal-venv/bin/python" -B deploy/contabo-datomic-pro/rehearsal-foundation/test_persisted_wire.py "$stage/input"
  sudo chown -R 10001:10001 "$stage/input" "$stage/output"
fi
# Whole stack and all secrets belong to the disposable runner. Existing data is refused.
cd "$root/deploy/contabo-datomic-pro"
[[ ! -e .secrets && ! -e .build ]]
sudo ./init-secrets.sh
./prepare-build.sh
"${compose[@]}" build transactor
"${compose[@]}" up -d postgres transactor
for i in $(seq 1 90); do
  pg=$("${compose[@]}" ps -q postgres)
  tr=$("${compose[@]}" ps -q transactor)
  if [[ -n $pg && -n $tr && $(docker inspect -f '{{.State.Health.Status}}' "$pg") == healthy && $(docker inspect -f '{{.State.Running}}' "$tr") == true ]]; then break; fi
  sleep 2
done
[[ -n $pg && -n $tr && $(docker inspect -f '{{.State.Health.Status}}' "$pg") == healthy && $(docker inspect -f '{{.State.Running}}' "$tr") == true ]]
# Compose create does not implement --no-deps on the hosted runner.
# Use the documented up options, create without starting, no deps/rebuild/pull.
"${compose[@]}" up --no-start --no-deps --no-recreate --no-build --pull never bootstrap >/dev/null
[[ $("${compose[@]}" ps -q postgres) == "$pg" && $("${compose[@]}" ps -q transactor) == "$tr" ]]
boot=$("${compose[@]}" ps -a -q bootstrap)
[[ $boot =~ ^[a-f0-9]{64}$ ]]
docker start "$boot" >/dev/null
[[ $(timeout 180 docker wait "$boot") == 0 && $(docker inspect -f '{{.State.OOMKilled}}' "$boot") == false ]]
image=$(docker inspect -f '{{.Image}}' "$tr")
[[ $image =~ ^sha256:[a-f0-9]{64}$ ]]
network="${project}_storage"
[[ $(docker network inspect -f '{{.Internal}}' "$network") == true ]]
run_job() {
  local mode=$1 output_mode=$2 marker=$3 id
  id=$(docker create --network "$network" --read-only --tmpfs /tmp:rw,nosuid,nodev,size=256m,mode=1777 \
    --user 10001:10001 --cap-drop ALL --security-opt no-new-privileges:true --memory 2g --cpus 1.5 --pids-limit 256 \
    --env ODISSEU_SYNTHETIC_FRAMED_CI=ci-framed-fixture-only-v1 --env SYNTHETIC_FIXTURE_CODE=/fixture-code \
    --mount "type=bind,src=$root/deploy/contabo-datomic-pro/rehearsal-foundation,dst=/fixture-code/rehearsal-foundation,readonly" \
    --mount "type=bind,src=$root/deploy/contabo-datomic-pro/synthetic-persisted-proof,dst=/fixture-code/synthetic-persisted-proof,readonly" \
    --mount "type=bind,src=$root/deploy/contabo-datomic-pro/synthetic-history-proof,dst=/fixture-code/synthetic-history-proof,readonly" \
    --mount "type=bind,src=$stage/input,dst=/proof-input,readonly" \
    --volume "$stage/output:/proof-output:$output_mode" \
    --mount "type=bind,src=$root/deploy/contabo-datomic-pro/.secrets/datomic_password,dst=/run/secrets/datomic_password,readonly" \
    --mount "type=bind,src=$root/deploy/contabo-datomic-pro/.secrets/pg_ca,dst=/run/secrets/pg_ca,readonly" \
    --entrypoint /bin/sh "$image" -c 'cd /opt/datomic && exec java -Xms128m -Xmx1536m -Dlogback.configurationFile=/fixture-code/synthetic-persisted-proof/logback.xml -cp "$(bin/classpath)" clojure.main /fixture-code/rehearsal-foundation/test_persisted_frames.clj "$1"' proof "$mode")
  [[ $id =~ ^[a-f0-9]{64}$ ]]
  jobids+=("$id")
  docker start "$id" >/dev/null
  local rc; rc=$(timeout 240 docker wait "$id")
  [[ $rc == 0 && $(docker inspect -f '{{.State.OOMKilled}}' "$id") == false ]] || {
    # Static refusal category only; never print exceptions, URI, creds, rows.
    docker logs "$id" 2>&1 | grep -E '^SYNTHETIC_FRAME_FIXTURE_REFUSED [A-Za-z0-9_.-]+$' || :
    return 2
  }
  docker logs "$id" 2>&1 | grep -Fx "$marker"
}
if [[ $mode == scaled ]]; then
  cd "$root"
  clojure -J-Xmx256m -M deploy/contabo-datomic-pro/rehearsal-streaming-target/test_streaming_peer.clj
  "$RUNNER_TEMP/rehearsal-venv/bin/python" -B -m unittest discover -s deploy/contabo-datomic-pro/rehearsal-streaming-target -p test_disk_map.py
  "$RUNNER_TEMP/rehearsal-venv/bin/python" -B deploy/contabo-datomic-pro/rehearsal-streaming-target/test_scaled_sql_gateway.py "$root" "$stage" "$image" "$network"
elif [[ $mode == v2 ]]; then
  cd "$root"
  "$RUNNER_TEMP/rehearsal-venv/bin/python" -B deploy/contabo-datomic-pro/rehearsal-foundation/test_v2_sql_bridge.py "$root" "$stage" "$image" "$network"
else
  run_job replay rw SYNTHETIC_ENCRYPTED_FRAME_SQL_REPLAY_PASS
  # Fresh process, same persisted SQL storage, output mounted read-only.
  run_job verify ro SYNTHETIC_ENCRYPTED_FRAME_SQL_READONLY_VERIFY_PASS
fi
