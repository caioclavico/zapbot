#!/usr/bin/env python3
"""Build a reproducible code-only source package from an exact Git commit.

No working-tree files, untracked files, runtime secrets or database artifacts.
No network, deployment, Docker, database or production operations.
"""
import argparse
import gzip
import hashlib
import io
import json
import os
import re
import subprocess
import tarfile
from pathlib import Path

PATHS = ("deps.edn", "src/clj", "migrations", "deploy/contabo-datomic-pro/http-fixture",
         "src/js/adapters/http", "src/js/observability")
ROOT = Path(__file__).resolve().parents[3]
MAX_SOURCE = 64 * 1024 * 1024


def require(ok):
    if not ok:
        raise ValueError("synthetic_source_package_refused")


def verify_archive(raw):
    rows = {}
    total = 0
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as archive:
        for member in archive:
            p = Path(member.name)
            require(not p.is_absolute() and ".." not in p.parts and member.name not in rows)
            if member.isdir():
                continue
            require(member.isfile() and any(member.name == x or member.name.startswith(x + "/") for x in PATHS))
            total += member.size
            require(total <= MAX_SOURCE and len(rows) < 2000)
            data = archive.extractfile(member).read()
            require(len(data) == member.size)
            rows[member.name] = hashlib.sha256(data).hexdigest()
    for name in ("deps.edn",
                 "migrations/pokemon/001-trainer-saves.edn",
                 "migrations/platform/001-bloqueio-admins.edn",
                 "deploy/contabo-datomic-pro/http-fixture/odisseu/staging/http_proof.clj",
                 "deploy/contabo-datomic-pro/http-fixture/synthetic-transport.cjs",
                 "src/js/adapters/http/pokemon-jvm-client.cjs",
                 "src/js/observability/odisseu-telemetry.cjs"):
        require(name in rows)
    return rows


def build(revision):
    require(re.fullmatch(r"[0-9a-f]{40}", revision))
    resolved = subprocess.check_output(["git", "rev-parse", revision + "^{commit}"], cwd=ROOT, text=True).strip()
    require(resolved == revision)
    raw = subprocess.check_output(["git", "archive", "--format=tar", revision, "--", *PATHS], cwd=ROOT)
    require(len(raw) <= MAX_SOURCE)
    rows = verify_archive(raw)
    buffer = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=buffer, compresslevel=9, mtime=0) as stream:
        stream.write(raw)
    packed = buffer.getvalue()
    manifest = {"revision": revision, "archiveSha256": hashlib.sha256(packed).hexdigest(),
                "files": rows}
    return packed, (json.dumps(manifest, sort_keys=True, separators=(",", ":")) + "\n").encode()


def exclusive(path, content):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("revision")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    manifest_path = args.output.with_suffix(args.output.suffix + ".manifest.json")
    require(not args.output.exists() and not args.output.is_symlink()
            and not manifest_path.exists() and not manifest_path.is_symlink())
    packed, manifest = build(args.revision)
    exclusive(args.output, packed)
    exclusive(manifest_path, manifest)
    print("SYNTHETIC_SOURCE_PACKAGE_PASS")


if __name__ == "__main__":
    main()
