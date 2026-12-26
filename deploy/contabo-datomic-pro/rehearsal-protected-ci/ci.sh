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
attempt=$(python3 -c 'import uuid;print(uuid.uuid4())')
project="odisseu-rehearsal-$attempt"
compose=(docker compose --env-file /dev/null --project-name "$project" --project-directory "$root" -f "$root/compose.yaml" --profile rehearsal-target)
[[ -z $(docker ps -aq --filter "label=com.docker.compose.project=$project") && -z $(docker volume ls -q --filter "label=com.docker.compose.project=$project") && -z $(docker network ls -q --filter "label=com.docker.compose.project=$project") ]]
target=/opt/odisseu-contabo-rehearsal
[[ ! -e "$target" && ! -L "$target" && ! -e "$root/.build" ]]
# No private host credentials or data: fresh random test secrets, isolated
# ephemeral runner. Do not copy anything from an existing project.
sudo env PYTHONDONTWRITEBYTECODE=1 "$RUNNER_TEMP/protected-ci-venv/bin/python" -B - "$root/rehearsal-target" "$target" <<'PY'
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
stage=$(mktemp -d "$RUNNER_TEMP/protected-ci.XXXXXXXX")
cid=""
finish(){ local rc=$?; trap - EXIT; if [[ $cid =~ ^[a-f0-9]{64}$ ]]; then docker rm -f "$cid" >/dev/null 2>&1 || :; fi; "${compose[@]}" down --volumes >/dev/null 2>&1 || :; exit "$rc"; }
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
# Prove fixture SQL role/KVS privileges and TLS before starting transactor;
# no password or secret read, output exactly boolean confirmations.
sql_check=$(docker exec -u postgres "$pg" psql -X -At -v ON_ERROR_STOP=1 -U postgres -d odisseu_rehearsal -c "SELECT (NOT rolsuper AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication) AND has_database_privilege(rolname, 'odisseu_rehearsal','CONNECT') AND has_table_privilege(rolname,'public.datomic_kvs','SELECT') AND has_table_privilege(rolname,'public.datomic_kvs','INSERT') AND has_table_privilege(rolname,'public.datomic_kvs','UPDATE') AND has_table_privilege(rolname,'public.datomic_kvs','DELETE') FROM pg_roles WHERE rolname='datomic_rehearsal'")
[[ $sql_check == t && $(docker exec -u postgres "$pg" psql -X -At -v ON_ERROR_STOP=1 -U postgres -d odisseu_rehearsal -c 'SHOW ssl') == on ]]
echo SYNTHETIC_REHEARSAL_PG_TLS_ROLE_PASS
tx=$(create rehearsal-transactor);docker start "$tx" >/dev/null
# Resolve the advertised service only to the exact dedicated endpoint,
# never loopback/host/public IP, and verify nonsecret bind properties.
tx_ip=$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$tx")
[[ $tx_ip =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ && $(docker exec "$tx" getent ahostsv4 rehearsal-transactor | awk '{print $1}' | sort -u) == "$tx_ip" ]]
# A pre-ready SQL catalog can list names before the transactor accepts
# transactions. Wait on its exact dedicated private listener, no extra writes.
for i in $(seq 1 60); do
  if timeout 3 docker exec "$tx" /bin/bash -c '</dev/tcp/rehearsal-transactor/4334' >/dev/null 2>&1; then break; fi
  [[ $(docker inspect -f '{{.State.Running}}' "$tx") == true ]]
  sleep 2
done
if ! timeout 3 docker exec "$tx" /bin/bash -c '</dev/tcp/rehearsal-transactor/4334' >/dev/null 2>&1; then
  echo SYNTHETIC_REHEARSAL_TRANSACTOR_LISTENER_REFUSED
  docker inspect -f '{{.State.Status}} {{.State.OOMKilled}} {{.State.ExitCode}}' "$tx"
  if docker exec "$tx" getent hosts rehearsal-transactor >/dev/null 2>&1; then echo SYNTHETIC_REHEARSAL_TRANSACTOR_DNS_PASS; fi
  # Coarse static exception classes only, never transactor logs/properties.
  docker exec "$tx" /bin/sh -c 'find /tmp/datomic-log -type f -name "*.log" -exec grep -hoE "(java\.sql\.[A-Za-z]+Exception|javax\.net\.ssl\.[A-Za-z]+Exception|java\.net\.[A-Za-z]+Exception)" {} + | sort -u | head -10' 2>/dev/null || :
  exit 2
fi
docker exec "$tx" /bin/sh -c "grep -Fxq 'host=rehearsal-transactor' /tmp/rehearsal-transactor.properties && grep -Fxq 'port=4334' /tmp/rehearsal-transactor.properties"
echo SYNTHETIC_REHEARSAL_TRANSACTOR_LISTENER_PASS
job(){
  local serv=$1 id
  id=$(create "$serv");docker start "$id" >/dev/null
  local rc=0
  rc=$(timeout 240 docker wait "$id") || rc=timeout
  if [[ $rc != 0 || $(docker inspect -f '{{.State.Status}} {{.State.OOMKilled}} {{.State.ExitCode}}' "$id") != 'exited false 0' ]]; then
    echo "SYNTHETIC_REHEARSAL_JOB_REFUSED $serv"
    docker inspect -f '{{.State.Status}} {{.State.OOMKilled}} {{.State.ExitCode}}' "$id"
    docker inspect -f '{{.State.Status}} {{.State.OOMKilled}} {{.State.ExitCode}}' "$tx"
    docker logs "$id" 2>&1 | grep -E '^REHEARSAL_TARGET_REFUSED [a-z-]+ [A-Za-z0-9._-]{1,100}$' || :
    # A Clojure compile/load failure occurs before the static catch; show
    # only classification (never raw exception/log content).
    if docker logs "$id" 2>&1 | grep -q 'Syntax error'; then echo SYNTHETIC_REHEARSAL_CLOJURE_COMPILE_REFUSED; fi
    return 2
  fi
  docker logs "$id" 2>&1 | grep -E '^REHEARSAL_GENESIS [A-Za-z0-9._:-]+ [A-Za-z0-9._:-]+ [0-9]+ [a-f0-9]{64} 272 0$' > "$stage/$serv.txt"
}
job rehearsal-bootstrap
job rehearsal-verify
"$RUNNER_TEMP/protected-ci-venv/bin/python" -B - "$root/rehearsal-target" "$stage" <<'PY'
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
# Fresh Client-Pro identity of both actual native genesis DBs. Stop the
# synthetic RO Peer immediately after proof to free resources before replay.
peer=$(create rehearsal-peer);docker start "$peer" >/dev/null
peer_ip=$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$peer")
[[ $peer_ip =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ && $(docker exec "$peer" getent ahostsv4 rehearsal-peer | awk '{print $1}' | sort -u) == "$peer_ip" ]]
for i in $(seq 1 90); do
  if timeout 3 docker exec "$peer" /bin/bash -c '</dev/tcp/rehearsal-peer/8998' >/dev/null 2>&1; then break; fi
  [[ $(docker inspect -f '{{.State.Running}}' "$peer") == true ]]
  sleep 2
done
if ! timeout 3 docker exec "$peer" /bin/bash -c '</dev/tcp/rehearsal-peer/8998' >/dev/null 2>&1; then
  echo SYNTHETIC_REHEARSAL_PEER_LISTENER_REFUSED
  docker inspect -f '{{.State.Status}} {{.State.OOMKilled}} {{.State.ExitCode}}' "$peer"
  exit 2
fi
echo SYNTHETIC_REHEARSAL_PEER_LISTENER_PASS
image=$(docker inspect -f '{{.Image}}' "$tx")
network="${project}_rehearsal_storage"
[[ $image =~ ^sha256:[a-f0-9]{64}$ && $(docker network inspect -f '{{.Internal}}' "$network") == true ]]
cid=$(docker create --pull never --network "$network" --log-driver json-file --log-opt max-size=64k --log-opt max-file=1 --read-only --tmpfs /tmp:rw,nosuid,nodev,size=256m,mode=1777 \
    --user 10001:10001 --cap-drop ALL --security-opt no-new-privileges:true --memory 2g --cpus 1.5 --pids-limit 256 \
    --env ODISSEU_PROTECTED_SYNTHETIC=hosted-synthetic-protected-ci-v1 \
    --mount "type=bind,src=$root/rehearsal-protected-ci,dst=/fixture-code,readonly" \
    --mount "type=bind,src=$target/private/secrets/peer_access,dst=/run/secrets/rehearsal_peer_access,readonly" \
    --mount "type=bind,src=$target/private/secrets/peer_secret,dst=/run/secrets/rehearsal_peer_secret,readonly" \
    --entrypoint /bin/sh "$image" -c 'exec java -Xmx1024m -cp "$(bin/classpath)" clojure.main /fixture-code/client_fixture.clj')
[[ $cid =~ ^[a-f0-9]{64}$ ]]
docker start "$cid" >/dev/null
[[ $(timeout 180 docker wait "$cid") == 0 && $(docker inspect -f '{{.State.OOMKilled}}' "$cid") == false ]]
docker logs "$cid" 2>&1 | grep -E '^CI_CLIENT_ID [A-Za-z0-9._:-]+ [A-Za-z0-9._:-]+ [A-Za-z0-9._:-]+ [0-9]+$' > "$stage/client.txt"
docker rm "$cid" >/dev/null
cid=""
docker stop -t 10 "$peer" >/dev/null
[[ $(docker inspect -f '{{.State.Running}}' "$peer") == false ]]
cd "$GITHUB_WORKSPACE"
"$RUNNER_TEMP/protected-ci-venv/bin/python" -B "$root/rehearsal-protected-ci/test_protected_sql.py" "$GITHUB_WORKSPACE" "$stage" "$attempt" "$pg" "$tx" "$peer" "$network"
