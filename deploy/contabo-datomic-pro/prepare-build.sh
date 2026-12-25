#!/bin/sh
# Fetch only official pinned release, no execution of distribution on host.
set -eu
umask 077
cd "$(dirname "$0")"
[ "$(uname -m)" = x86_64 ] || { echo "amd64 staging only"; exit 2; }
[ ! -e .build ] || { echo "existing build retained; review before retry"; exit 2; }
mkdir -m 700 .build
archive=".build/datomic-pro-1.0.7745.zip"
curl --proto '=https' --tlsv1.2 --fail --silent --show-error --location \
 --max-time 300 https://datomic-pro-downloads.s3.amazonaws.com/1.0.7745/datomic-pro-1.0.7745.zip -o "$archive"
printf '%s  %s\n' 60ac6bc5f04fefb85a5aeef6a5e6c5369c5a880ca6b9f205e00a12719e7bd2dc "$archive" | sha256sum -c -
# Exact known hash prior to unpack; reject archive traversal.
python3 - "$archive" <<'PY'
import pathlib,sys,zipfile
with zipfile.ZipFile(sys.argv[1]) as z:
    for f in z.infolist():
        p=pathlib.PurePosixPath(f.filename)
        if p.is_absolute() or '..' in p.parts or not p.parts or p.parts[0]!='datomic-pro-1.0.7745':
            raise SystemExit('Archive path refused')
PY
unzip -q "$archive" -d .build
chmod -R a+rX .build/datomic-pro-1.0.7745
chmod +x .build/datomic-pro-1.0.7745/bin/*
