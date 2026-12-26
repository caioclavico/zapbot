#!/bin/sh
set -eu
umask 077
[ "$(cat /run/rehearsal-admission)" = REHEARSAL_TARGET_EXACT_ADMISSION_V1 ]
case "${1:-}" in
transactor)
 password=$(cat /run/secrets/rehearsal_datomic_password)
 case "$password" in *[!0-9a-f]*|'') exit 2;; esac
 [ "${#password}" = 64 ]
 cat > /tmp/rehearsal-transactor.properties <<PROPS
protocol=sql
host=rehearsal-transactor
port=4334
sql-url=jdbc:postgresql://rehearsal-postgres:5432/odisseu_rehearsal?sslmode=verify-full&sslrootcert=/run/secrets/rehearsal_pg_ca
sql-user=datomic_rehearsal
sql-password=$password
sql-driver-class=org.postgresql.Driver
sql-validation-query=select 1
encrypt-channel=true
memory-index-threshold=32m
memory-index-max=256m
object-cache-max=256m
data-dir=/tmp/datomic-data
log-dir=/tmp/datomic-log
PROPS
 unset password
 exec bin/transactor -Xms256m -Xmx2g /tmp/rehearsal-transactor.properties;;
bootstrap|verify|peer)
 exec java -Xms128m -Xmx1536m -XX:+UseG1GC --enable-native-access=ALL-UNNAMED -cp "$(bin/classpath)" clojure.main /rehearsal-code/bootstrap.clj "$1";;
*) exit 2;;
esac
