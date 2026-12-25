#!/bin/bash
# Fresh synthetic-only staging; no automatic retry or deletion.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
[[ $(id -u) == 0 && $(uname -m) == x86_64 ]]
# Never allow an ambient Compose file, project, environment, profile, or
# remote Docker endpoint to redirect the synthetic-only installation.
for selector in COMPOSE_FILE COMPOSE_PROJECT_NAME COMPOSE_PROFILES COMPOSE_ENV_FILES COMPOSE_PATH_SEPARATOR COMPOSE_DISABLE_ENV_FILE COMPOSE_COMPATIBILITY; do
  [[ ! -v "$selector" ]] || { echo 'Ambient Compose selector refused'; exit 2; }
done
[[ -z ${DOCKER_HOST:-} || ${DOCKER_HOST:-} == unix:///var/run/docker.sock ]] || { echo 'Local Docker socket required'; exit 2; }
[[ -z ${DOCKER_CONTEXT:-} || ${DOCKER_CONTEXT:-} == default ]] || { echo 'Local Docker context required'; exit 2; }
[[ $(docker context inspect --format '{{.Endpoints.docker.Host}}') == unix:///var/run/docker.sock ]] || { echo 'Local Docker socket required'; exit 2; }
compose=(docker compose --project-name odisseu-contabo-synthetic --project-directory "$PWD" --file "$PWD/compose.yaml" --env-file /dev/null)
[[ ! -e .build && ! -e .secrets && ! -e .homologation-attempt ]]
[[ -z $(docker ps -aq) && -z $(docker volume ls -q) ]] || { echo 'Dedicated empty Docker host required'; exit 2; }
printf '%s\n' 'synthetic-only-v1' > .homologation-attempt
./prepare-build.sh
./init-secrets.sh
"${compose[@]}" config --quiet
"${compose[@]}" build transactor
# Fail safely; never delete volumes, secrets, bootstrap or smoke containers.
trap '"${compose[@]}" stop peer transactor >/dev/null 2>&1 || true; echo STAGING_REFUSED_PRESERVED >&2' ERR
timeout -k 5s 300s "${compose[@]}" up -d postgres transactor
tls_ready() {
 local tls=0
 for i in $(seq 1 60); do
  tls=$("${compose[@]}" exec -T -u postgres postgres psql -X -At -U postgres -d odisseu_staging -c "SELECT count(*) FROM pg_stat_activity a JOIN pg_stat_ssl s USING(pid) WHERE a.usename='datomic_staging' AND s.ssl" 2>/dev/null || true)
  if [[ "$tls" =~ ^[1-9][0-9]*$ ]]; then return 0; fi
  sleep 5
 done
 return 1
}
tls_ready
# With logging:none, foreground Compose attach can hang before starting a task.
# Explicitly create/start and inspect exit status without attaching.
timeout -k 5s 120s "${compose[@]}" create --no-deps bootstrap
bid=$("${compose[@]}" ps -a -q bootstrap)
[[ -n "$bid" && $(docker inspect -f '{{.State.Status}}' "$bid") == created ]]
docker start "$bid" >/dev/null
[[ $(timeout -k 5s 200s docker wait "$bid") == 0 ]]
echo SYNTHETIC_BOOTSTRAP_EXIT_0
timeout -k 5s 120s "${compose[@]}" up -d --no-deps peer
peer_health() {
 for i in $(seq 1 60); do
  if "${compose[@]}" exec -T peer curl --silent --fail --insecure https://127.0.0.1:8998/health >/dev/null 2>&1; then return 0; fi
  sleep 5
 done
 return 1
}
peer_health
echo SYNTHETIC_PEER_HEALTH_PASS
# Retain named task containers and exit proof; no --rm or blind repeat.
sid=$(timeout -k 5s 60s "${compose[@]}" --profile qa run -d --no-deps --name odisseu-synthetic-smoke-first smoke)
[[ $(timeout -k 5s 180s docker wait "$sid") == 0 ]]
echo SYNTHETIC_FIRST_SMOKE_EXIT_0
"${compose[@]}" stop peer transactor
timeout -k 5s 120s "${compose[@]}" up -d --no-deps transactor peer
tls_ready
peer_health
rid=$(timeout -k 5s 60s "${compose[@]}" --profile qa run -d --no-deps --name odisseu-synthetic-smoke-restart smoke smoke-restart)
[[ $(timeout -k 5s 180s docker wait "$rid") == 0 ]]
echo SYNTHETIC_RESTART_SMOKE_EXIT_0
[[ $(docker network inspect -f '{{.Internal}}' odisseu-contabo-synthetic_clients) == true ]]
[[ $(docker network inspect -f '{{.Internal}}' odisseu-contabo-synthetic_storage) == true ]]
[[ -z $(docker ps --format '{{.Ports}}' | grep -- '->' || true) ]]
"${compose[@]}" ps --all
trap - ERR
echo SYNTHETIC_STAGING_PASS
