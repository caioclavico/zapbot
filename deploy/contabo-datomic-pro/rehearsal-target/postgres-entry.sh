#!/bin/sh
set -eu
[ "$(cat /run/rehearsal-admission)" = REHEARSAL_TARGET_EXACT_ADMISSION_V1 ]
[ "${POSTGRES_DB:-}" = odisseu_rehearsal ]
[ "${POSTGRES_USER:-}" = postgres ]
exec /usr/local/bin/docker-entrypoint.sh postgres
