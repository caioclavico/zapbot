#!/bin/sh
set -eu
# Docker's init script runs only on an empty PGDATA.
umask 077
password="$(cat /run/secrets/datomic_password)"
case "$password" in *[!0-9a-f]*|'') exit 2;; esac
[ "${#password}" = 64 ] || exit 2
psql -X -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<SQL
CREATE ROLE datomic_staging LOGIN PASSWORD '$password' NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;
REVOKE ALL ON DATABASE odisseu_staging FROM PUBLIC;
GRANT CONNECT ON DATABASE odisseu_staging TO datomic_staging;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
CREATE TABLE public.datomic_kvs (id text NOT NULL PRIMARY KEY, rev integer, map text, val bytea);
REVOKE ALL ON TABLE public.datomic_kvs FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO datomic_staging;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.datomic_kvs TO datomic_staging;
SQL
unset password
cp /run/secrets/pg_cert "$PGDATA/staging-server.crt"
cp /run/secrets/pg_key "$PGDATA/staging-server.key"
chmod 600 "$PGDATA/staging-server.key"
printf '\nssl = on\nssl_cert_file = '\''staging-server.crt'\''\nssl_key_file = '\''staging-server.key'\''\n' >> "$PGDATA/postgresql.conf"
cat > "$PGDATA/pg_hba.conf" <<'HBA'
local all postgres peer
local all all reject
hostssl odisseu_staging datomic_staging 0.0.0.0/0 scram-sha-256
hostssl odisseu_staging datomic_staging ::/0 scram-sha-256
host all all 0.0.0.0/0 reject
host all all ::/0 reject
HBA
