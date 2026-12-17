"""Signed, short-lived admission for the exact reader-maintenance profile.

This is a guard for an executor, not a start/stop entry point. Callers must
hold the official lock and supply a fresh measurement from a trusted driver.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile

import a6_node_reader_maintenance_profile as profile

DOMAIN = b"odisseu/reader-maintenance/execute-node-only/v1\n"
ACTION = "replace-node-reader-only"
KEY = Path("/etc/odisseu-a6/node-only-operator-ed25519.der")
TTL = 120
MAX_PAYLOAD = 8192
ARTIFACT = {
    "imageId": profile.NODE, "imageRevision": profile.OVERLAY,
    "sourceRevision": profile.SOURCE, "archiveSha256": profile.ZIP_SHA,
    "archiveTarSha256": profile.ARCHIVE_SHA, "configDigest": profile.CONFIG,
}
HEX = r"[a-f0-9]{64}"


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).encode("ascii")


def sha(obj):
    return hashlib.sha256(canonical(obj)).hexdigest()


def valid(pattern, val):
    return type(val) is str and re.fullmatch(pattern, val) is not None


def require(value, code):
    if not value:
        raise ValueError(code)


@dataclass(frozen=True)
class Admission:
    transaction: str
    message_sha256: str
    origin_sha256: str
    expires_at: int


def read_key():
    for d in KEY.parents:
        info = d.lstat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022,
                "reader-maintenance-key-untrusted")
    fd = os.open(KEY, os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        s = os.fstat(f.fileno())
        require(stat.S_ISREG(s.st_mode) and s.st_uid == 0 and s.st_nlink == 1 and s.st_size == 44
                and stat.S_IMODE(s.st_mode) == 0o444, "reader-maintenance-key-untrusted")
        return f.read(45)


def verify_operator(message, signature):
    try:
        require(os.geteuid()==0, "reader-maintenance-root-required")
        key=read_key()
        require(len(key)==44, "reader-maintenance-key-untrusted")
        with tempfile.TemporaryDirectory(prefix="reader-op-verify-") as temp:
            d=Path(temp)
            for n, data in (("key.der",key),("message",message),("signature",signature)):
                (d/n).write_bytes(data)
            r=subprocess.run(["/usr/bin/openssl","pkeyutl","-verify","-pubin","-keyform","DER",
                 "-rawin","-inkey",str(d/"key.der"),"-in",str(d/"message"),"-sigfile",str(d/"signature")],
                timeout=5,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,check=False)
            return r.returncode==0
    except (OSError,ValueError,subprocess.SubprocessError):
        return False


def bind_origin(snapshot):
    required={"hold","containers","nodeMounts","plannedMounts","datomicExclusive",
              "sourceWindow","sourcePlanSha256","checkpointSha256","runtimeConfigSha256",
              "backupManifestSha256","scopeKeyFingerprint", "scopeSpecSha256"}
    require(type(snapshot) is dict and set(snapshot)==required,"reader-maintenance-source-invalid")
    profile.check_topology(hold=snapshot["hold"], containers=snapshot["containers"],
                           node_mounts=snapshot["nodeMounts"], declared_mounts=snapshot["plannedMounts"],
                           datomic_exclusive=snapshot["datomicExclusive"])
    require(valid(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", snapshot["sourceWindow"])
            and all(valid(HEX,snapshot[k]) for k in (
              "sourcePlanSha256","checkpointSha256","runtimeConfigSha256","backupManifestSha256",
              "scopeKeyFingerprint", "scopeSpecSha256")), "reader-maintenance-source-invalid")
    return sha(snapshot)


def authorize(payload, signature, *, artifact, measure, locked, clock, verify=verify_operator):
    """Pure admission. It cannot reserve an attempt, import or start anything."""
    require(locked() is True,"reader-maintenance-lock-required")
    require(type(payload) is bytes and 1<=len(payload)<=MAX_PAYLOAD
            and type(signature) is bytes and len(signature)==64,"reader-maintenance-envelope-invalid")
    try:
        value=json.loads(payload)
        require(type(value) is dict and canonical(value)==payload,"reader-maintenance-envelope-invalid")
    except (TypeError,UnicodeError,ValueError) as exc:
        raise ValueError("reader-maintenance-envelope-invalid") from exc
    require(set(value)=={"action","transaction","artifact","originSha256","issuedAt","expiresAt"}
            and value["action"]==ACTION and valid(r"[a-f0-9]{48}",value["transaction"])
            and value["artifact"]==ARTIFACT
            and all(artifact.get(k)==v for k,v in ARTIFACT.items())
            and artifact.get("labOnly") is True
            and valid(HEX,value["originSha256"]),
            "reader-maintenance-exact-profile-required")
    t=clock()
    issued,expires=value["issuedAt"],value["expiresAt"]
    require(type(t) is int and type(issued) is int and type(expires) is int
            and issued<=t<expires and 0<expires-issued<=TTL,"reader-maintenance-authorization-expired")
    before=bind_origin(measure())
    require(before==value["originSha256"],"reader-maintenance-origin-drift")
    msg=DOMAIN+payload
    require(verify(msg,signature) is True,"reader-maintenance-operator-signature-invalid")
    after=bind_origin(measure())
    ended=clock()
    require(locked() is True and before==after and type(ended) is int and t<=ended<expires,
            "reader-maintenance-origin-drift")
    return Admission(value["transaction"], hashlib.sha256(msg).hexdigest(),before,expires)


def replay_guard(admission, *, existing_attempt, existing_registration):
    """Read-only duplicate check. A real driver must still reserve atomically."""
    require(type(admission) is Admission and existing_attempt(admission.transaction) is False
            and existing_registration(admission.transaction) is False,
            "reader-maintenance-transaction-used")
