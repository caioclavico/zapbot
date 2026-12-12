"""Read-only verifier for an operator-enrolled Node-only rollback origin."""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile

ROOT = Path("/etc/odisseu-a6/post-v3-node-origins")
PUBLIC_KEY = Path("/etc/odisseu-a6/node-only-operator-ed25519.der")
DOMAIN = b"odisseu/post-v3/verified-node-origin/v1\n"
DIGEST = r"sha256:[a-f0-9]{64}"
HEX = r"[a-f0-9]{64}"
REV = r"[a-f0-9]{40}"
WINDOW = r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}"
BINDING = {"rollbackNodeSha", "rollbackOriginProof"}
FIELDS = {
    "baseWindow": WINDOW, "basePlanSha256": HEX, "baseRevision": REV,
    "baseNodeDigest": DIGEST, "jvmDigest": DIGEST, "nodeDigest": DIGEST,
    "nodeRevision": REV, "artifactSha256": HEX, "observationSha256": HEX,
    "system": r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}",
    "database": r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", "auditCodeSha256": HEX,
}


def blocked():
    return ValueError("post_v3_node_origin_unverified")


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True,
                      separators=(",", ":"), allow_nan=False).encode("ascii")


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def _read_private(path, mode, limit):
    if path.resolve(strict=True) != path:
        raise blocked()
    for parent in path.parents:
        s = parent.lstat()
        if not stat.S_ISDIR(s.st_mode) or s.st_uid != 0 or s.st_mode & 0o022:
            raise blocked()
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        s = os.fstat(f.fileno())
        if (not stat.S_ISREG(s.st_mode) or s.st_nlink != 1 or s.st_uid != 0
                or stat.S_IMODE(s.st_mode) != mode or not 1 <= s.st_size <= limit):
            raise blocked()
        raw = f.read(limit + 1)
        if len(raw) != s.st_size:
            raise blocked()
        return raw


def _verify_operator(message, signature):
    key = _read_private(PUBLIC_KEY, 0o444, 512)
    with tempfile.TemporaryDirectory(prefix="a6-verify-node-origin-") as directory:
        root = Path(directory)
        for name, data in (("key", key), ("body", message), ("sig", signature)):
            (root / name).write_bytes(data)
        return subprocess.run(
            ["/usr/bin/openssl", "pkeyutl", "-verify", "-pubin", "-keyform", "DER",
             "-inkey", str(root / "key"), "-rawin", "-in", str(root / "body"),
             "-sigfile", str(root / "sig")], stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False
        ).returncode == 0


def verify_record(raw, *, load_base, verify_signature):
    """Verify canonical content, independent operator and immutable legacy base."""
    try:
        record = json.loads(raw)
        if canonical(record) + b"\n" != raw or set(record) != {"origin", "operatorSignature"}:
            raise blocked()
        o = record["origin"]
        if (type(o) is not dict or set(o) != set(FIELDS)
                or any(type(o[k]) is not str or not re.fullmatch(pattern, o[k])
                       for k, pattern in FIELDS.items())
                or o["nodeRevision"] == o["baseRevision"]
                or len({o["nodeDigest"], o["jvmDigest"], o["baseNodeDigest"]}) != 3):
            raise blocked()
        sig = base64.b64decode(record["operatorSignature"], validate=True)
        if (len(sig) != 64 or base64.b64encode(sig).decode("ascii") != record["operatorSignature"]
                or verify_signature(DOMAIN + canonical(o), sig) is not True):
            raise blocked()
        base = load_base(o["baseWindow"])
        if (BINDING & base.keys() or digest(base) != o["basePlanSha256"]
                or base["windowId"] != o["baseWindow"] or base["imageSha"] != o["baseRevision"]
                or base["nodeDigest"] != o["baseNodeDigest"] or base["jvmDigest"] != o["jvmDigest"]
                or any(o[k] != base[k] for k in ("system", "database", "auditCodeSha256"))):
            raise blocked()
        return o, hashlib.sha256(raw).hexdigest()
    except (ValueError, TypeError, KeyError, OSError, AttributeError, binascii.Error,
            UnicodeError, subprocess.SubprocessError):
        raise blocked() from None


def read_origin(node_digest, load_base):
    if type(node_digest) is not str or not re.fullmatch(DIGEST, node_digest):
        raise blocked()
    d = ROOT.lstat()
    if not stat.S_ISDIR(d.st_mode) or stat.S_IMODE(d.st_mode) != 0o700 or d.st_uid != 0:
        raise blocked()
    record = ROOT / (node_digest.removeprefix("sha256:") + ".json")
    origin, proof = verify_record(_read_private(record, 0o600, 16384), load_base=load_base,
                                  verify_signature=_verify_operator)
    if origin["nodeDigest"] != node_digest:
        raise blocked()
    return origin, proof


def validate_plan_binding(plan, load_base, read=None):
    """Legacy plans are unchanged; mixed plans reverify their precise enrollment."""
    if not BINDING & plan.keys():
        return
    if not BINDING <= plan.keys():
        raise blocked()
    o, proof = (read or read_origin)(plan["rollbackNodeDigest"], load_base)
    if (plan["rollbackOriginProof"] != proof or plan["rollbackNodeSha"] != o["nodeRevision"]
            or plan["rollbackSha"] != o["baseRevision"] or plan["rollbackJvmDigest"] != o["jvmDigest"]
            or plan["rollbackNodeDigest"] != o["nodeDigest"]
            or any(plan[k] != o[k] for k in ("system", "database", "auditCodeSha256"))):
        raise blocked()
