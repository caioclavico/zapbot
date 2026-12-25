#!/bin/sh
# Execute only on the verified dedicated staging VPS, from root.
# No existing data or secrets are overwritten.
set -eu
umask 077
cd "$(dirname "$0")"
[ "$(id -u)" = 0 ] || { echo "root required"; exit 2; }
[ ! -e .secrets ] || { echo "existing secrets retained; review"; exit 2; }
mkdir -m 700 .secrets
cd .secrets
for name in pg_admin datomic_password peer_access peer_secret; do openssl rand -hex 32 > "$name"; done
openssl req -x509 -newkey rsa:3072 -nodes -keyout ca.key -out pg_ca -days 365 \
 -subj '/CN=Odisseu Synthetic Staging CA' -addext 'basicConstraints=critical,CA:TRUE' >/dev/null 2>&1
openssl req -newkey rsa:3072 -nodes -keyout pg_key -out pg.csr -subj '/CN=postgres' >/dev/null 2>&1
printf '%s\n' 'subjectAltName=DNS:postgres' 'extendedKeyUsage=serverAuth' 'keyUsage=digitalSignature,keyEncipherment' > pg.ext
openssl x509 -req -in pg.csr -CA pg_ca -CAkey ca.key -CAcreateserial -out pg_cert -days 90 -extfile pg.ext >/dev/null 2>&1
# Compose bind-based secrets retain source mode; parent root 0700 prevents
# host access while only explicit containers can read the individual files.
chmod 0444 pg_admin datomic_password peer_access peer_secret pg_ca pg_cert pg_key
chmod 0600 ca.key pg.csr pg.ext pg_ca.srl
openssl verify -CAfile pg_ca -verify_hostname postgres pg_cert >/dev/null
echo "Dedicated staging secrets and PG TLS certificate ready"
