#!/bin/sh
set -eu
umask 077
case "${1:-}" in
 transactor)
  password="$(cat /run/secrets/datomic_password)"
  case "$password" in *[!0-9a-f]*|'') exit 2;; esac
  [ "${#password}" = 64 ] || exit 2
  cat > /tmp/staging-transactor.properties <<PROPS
protocol=sql
host=transactor
port=4334
sql-url=jdbc:postgresql://postgres:5432/odisseu_staging
sql-user=datomic_staging
sql-password=$password
sql-driver-class=org.postgresql.Driver
sql-driver-params=sslmode=verify-full&sslrootcert=/run/secrets/pg_ca
sql-validation-query=select 1
encrypt-channel=true
memory-index-threshold=32m
memory-index-max=256m
object-cache-max=256m
data-dir=/tmp/datomic-data
log-dir=/tmp/datomic-log
PROPS
  unset password
  exec bin/transactor -Xms256m -Xmx2g /tmp/staging-transactor.properties ;;
 bootstrap|peer|smoke-first|smoke-restart)
  mode="$1"
  cp="$(bin/classpath):/opt/staging"
  exec java -server -Xms128m -Xmx1536m -XX:+UseG1GC --enable-native-access=ALL-UNNAMED -cp "$cp" clojure.main /opt/staging/staging.clj "$mode" ;;
 *) exit 2 ;;
esac
