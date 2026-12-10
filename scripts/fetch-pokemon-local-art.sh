#!/bin/sh
# Build-time only. No secrets, game state or uploads.
set -eu
index="$1"
out="$2"
rev=$(node -e 'const i=require(process.argv[1]); const r=i.provenance.artRevision; if (!/^[a-f0-9]{40}$/.test(r)) process.exit(1); console.log(r)' "$index")
src=$(mktemp -d)
trap 'rm -rf "$src"' EXIT
git -C "$src" init -q
git -C "$src" remote add origin https://github.com/PokeAPI/sprites.git
git -C "$src" config remote.origin.promisor true
git -C "$src" config remote.origin.partialclonefilter blob:none
git -C "$src" sparse-checkout init --no-cone
git -C "$src" sparse-checkout set --no-cone --stdin <<'PATHS'
/sprites/pokemon/*.png
/sprites/pokemon/shiny/*.png
/sprites/pokemon/other/official-artwork/*.png
/sprites/pokemon/other/official-artwork/shiny/*.png
/sprites/pokemon/versions/generation-ix/scarlet-violet/icons/*.png
PATHS
git -C "$src" -c http.lowSpeedLimit=1024 -c http.lowSpeedTime=30 fetch --no-tags --depth=1 --filter=blob:none origin "$rev"
git -C "$src" -c http.lowSpeedLimit=1024 -c http.lowSpeedTime=30 checkout --detach --quiet FETCH_HEAD
node scripts/build-pokemon-local-art.cjs "$src" "$index" "$out"
