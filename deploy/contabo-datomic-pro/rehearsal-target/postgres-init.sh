#!/bin/sh
set -eu
umask 077
[ "$(cat /run/rehearsal-admission)" = REHEARSAL_TARGET_EXACT_ADMISSION_V1 ]
[ "$POSTGRES_DB" = odisseu_rehearsal ] && [ "$POSTGRES_USER" = postgres ]
password=$(cat /run/secrets/rehearsal_datomic_password)
case "$password" in *[!0-9a-f]*|'') exit 2;; esac
[ "${#password}" = 64 ]
psql -X -q -v ON_ERROR_STOP=1 --username postgres --dbname odisseu_rehearsal <<SQL
CREATE ROLE datomic_rehearsal LOGIN PASSWORD '$password' NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;
REVOKE ALL ON DATABASE odisseu_rehearsal FROM PUBLIC;
GRANT CONNECT ON DATABASE odisseu_rehearsal TO datomic_rehearsal;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
CREATE TABLE public.datomic_kvs (id text NOT NULL PRIMARY KEY, rev integer, map text, val bytea);
REVOKE ALL ON TABLE public.datomic_kvs FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO datomic_rehearsal;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.datomic_kvs TO datomic_rehearsal;
SQL
unset password
cp /run/secrets/rehearsal_pg_cert "$PGDATA/rehearsal-server.crt"
cp /run/secrets/rehearsal_pg_key "$PGDATA/rehearsal-server.key"
chmod 600 "$PGDATA/rehearsal-server.key"
printf '\nssl = on\nssl_cert_file = '\''rehearsal-server.crt'\''\nssl_key_file = '\''rehearsal-server.key'\''\n' >> "$PGDATA/postgresql.conf"
cat > "$PGDATA/pg_hba.conf" <<'HBA'
local all postgres peer
local all all reject
hostssl odisseu_rehearsal datomic_rehearsal 0.0.0.0/0 scram-sha-256
hostssl odisseu_rehearsal datomic_rehearsal ::/0 scram-sha-256
host all all 0.0.0.0/0 reject
host all all ::/0 reject
HBA
