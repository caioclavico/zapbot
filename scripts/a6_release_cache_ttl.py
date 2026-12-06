#!/usr/bin/env python3
"""Expire sealed, disposable A6 release transport files; never touch live state."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import time

CACHE = Path("/var/lib/odisseu-a6/release-cache")
TTL = 24 * 60 * 60
SEAL = ".imported.json"
PIN = ".pin"
STAGE = re.compile(r"[a-f0-9]{40}\.[a-zA-Z0-9]{8,32}")
INPUTS = frozenset((
    "node.json", "node.tar.gz", "jvm.json", "jvm.tar.gz", "admin.tar",
    "admin-kit.json", "a6-provision-admin.sh", "a6_validate_admin_bundle.py",
    "node.zip", "jvm.zip", "admin.zip", "artifacts.json",
))


def private_dir(path, uid):
    info = path.lstat()
    return stat.S_ISDIR(info.st_mode) and info.st_uid == uid and stat.S_IMODE(info.st_mode) == 0o700


def plain_file(path, uid, device):
    st = path.lstat()
    return (stat.S_ISREG(st.st_mode) and st.st_uid == uid and st.st_dev == device
            and st.st_nlink == 1)


def fingerprint(path, uid, device):
    if not plain_file(path, uid, device):
        raise ValueError("not a private regular file")
    st = path.lstat()
    return [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns]


def seal(directory, now, uid):
    """Call only after verified import, administrative installation and plan preflight."""
    files = list(directory.iterdir())
    if not files or any(p.name not in INPUTS for p in files):
        raise ValueError("unrecognized files or already sealed")
    if not {"node.tar.gz", "jvm.tar.gz"} <= {p.name for p in files}:
        raise ValueError("missing release archives")
    device = directory.lstat().st_dev
    data = {"closedAt": now, "files": {p.name: fingerprint(p, uid, device) for p in files}}
    fd = os.open(directory / SEAL, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as stream:
        json.dump(data, stream, sort_keys=True)


def eligible(directory, now, uid):
    device = directory.lstat().st_dev
    names = {f.name for f in directory.iterdir()}
    if PIN in names or SEAL not in names or not names <= INPUTS | {SEAL}:
        return None
    marker = directory / SEAL
    if not plain_file(marker, uid, device) or marker.lstat().st_size > 32768:
        return None
    try:
        data = json.loads(marker.read_text())
        when = data["closedAt"]
        files = data["files"]
        if type(when) is not int or when <= 0 or now - when < TTL:
            return None
        if not isinstance(files, dict) or not files or not files.keys() <= INPUTS:
            return None
        current = names - {SEAL}
        # A previous sweep may have been interrupted mid-unlink. It may not add files.
        if not current <= files.keys():
            return None
        if any(fingerprint(directory / f, uid, device) != files[f] for f in current):
            return None
        return sorted(current)
    except (KeyError, ValueError, TypeError, OSError):
        return None


def run(root, *, now, uid, apply=False, stage_to_seal=None):
    if root.is_symlink() or root.resolve(strict=True) != root or not private_dir(root, uid):
        raise ValueError("cache directory must be private and canonical")
    lock = os.open(root / ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(lock, "r+") as handle:
        st = os.fstat(handle.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_uid != uid or st.st_nlink != 1:
            raise ValueError("invalid cache lock")
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        device = root.lstat().st_dev
        if stage_to_seal:
            if not STAGE.fullmatch(stage_to_seal):
                raise ValueError("invalid stage name")
            stage = root / stage_to_seal
            if not private_dir(stage, uid) or stage.lstat().st_dev != device:
                raise ValueError("invalid stage directory")
            seal(stage, now, uid)
            return {"sealed": True, "ttlHours": TTL // 3600}
        candidates, byte_count = 0, 0
        for stage in sorted(root.iterdir()):
            if not STAGE.fullmatch(stage.name) or not private_dir(stage, uid):
                continue
            if stage.lstat().st_dev != device:
                continue
            names = eligible(stage, now, uid)
            if names is None:
                continue
            candidates += 1
            for name in names:
                path = stage / name
                byte_count += path.lstat().st_blocks * 512
                if apply:
                    path.unlink()
            if apply:
                (stage / SEAL).unlink()
                stage.rmdir()
        return {"expiredStages": candidates, "allocatedBytes": byte_count, "applied": apply}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--apply", action="store_true")
    group.add_argument("--seal-after-import-and-preflight", metavar="STAGE")
    opts = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("must run as root on the dedicated cache")
    try:
        print(json.dumps(run(CACHE, now=int(time.time()), uid=0, apply=opts.apply,
                             stage_to_seal=opts.seal_after_import_and_preflight)))
    except BlockingIOError:
        print(json.dumps({"skipped": "cache_busy"}))
    except (ValueError, OSError) as exc:
        parser.exit(1, f"A6 release cache TTL skipped: {exc}\n")


if __name__ == "__main__":
    main()
