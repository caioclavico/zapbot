"""Private release scope. Never sends messages, changes HOLD, or writes policy."""
import hashlib
import hmac
import json
import os
import re
import secrets
import socket
import stat
import struct
import time
from pathlib import Path

GROUP = re.compile(r"[0-9]{5,24}(?:-[0-9]{5,24})?@g\.us")
LIMIT = 20_480


def fail():
    return ValueError("release_scope_unavailable")


def mac(key, *parts):
    return hmac.new(key, "\n".join(map(str, parts)).encode("ascii"), hashlib.sha256).hexdigest()


def read_key(path, uid):
    p = Path(path)
    if not p.is_absolute() or p.resolve(strict=True) != p:
        raise fail()
    fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        s = os.fstat(f.fileno())
        if (not stat.S_ISREG(s.st_mode) or s.st_uid not in {0, uid}
                or s.st_nlink != 1 or stat.S_IMODE(s.st_mode) != 0o400 or s.st_size != 32):
            raise fail()
        key = f.read(33)
    if len(key) != 32:
        raise fail()
    return key


def object_no_duplicates(pairs):
    d = {}
    for k, v in pairs:
        if k in d:
            raise fail()
        d[k] = v
    return d


def credentials(raw):
    return struct.unpack("3i", raw)


def receive_authenticated_line(sock, responder, limit, *, eof):
    raw = bytearray()
    while True:
        data, control, flags, _ = sock.recvmsg(min(4096, limit + 1 - len(raw)),
                                               socket.CMSG_SPACE(12))
        if flags & (socket.MSG_CTRUNC | socket.MSG_TRUNC):
            raise fail()
        if not data:
            if not eof or not raw.endswith(b"\n"):
                raise fail()
            return bytes(raw)
        if len(control) != 1:
            raise fail()
        level, kind, payload = control[0]
        if (level, kind) != (socket.SOL_SOCKET, socket.SCM_CREDENTIALS) or credentials(payload) != responder:
            raise fail()
        if b"\n" in raw:
            raise fail()
        raw.extend(data)
        if len(raw) > limit or (b"\n" in raw and raw.find(b"\n") != len(raw) - 1):
            raise fail()
        if raw.endswith(b"\n") and not eof:
            return bytes(raw)


def _read(path, key, opener, responder, identity, now):
    nonce = secrets.token_hex(24)
    at = now()
    fields = ("window", "origin", "candidate", "nodeDigest", "jvmDigest", "preview")
    req = {"op": "release-scope-read-v1", **dict(zip(fields, identity)),
           "at": at, "nonce": nonce,
           "mac": mac(key, "odisseu-scope/request-preflight-v1", *identity, at, nonce)}
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(3)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
        s.connect(str(path))
        if credentials(s.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)) != opener:
            raise fail()
        hello = {**req, "op": "release-scope-authenticate-v2",
                 "mac": mac(key, "odisseu-scope/authenticate-v2", *identity, at, nonce)}
        def send(record):
            s.sendall(json.dumps(record, separators=(",", ":"), ensure_ascii=True).encode("ascii") + b"\n")
        send(hello)
        proof = json.loads(receive_authenticated_line(s, responder, 512, eof=False),
                           object_pairs_hook=object_no_duplicates)
        if (type(proof) is not dict or set(proof) != {"op", "nonce", "at", "mac"}
                or proof["op"] != "release-scope-responder-v2" or proof["nonce"] != nonce
                or type(proof["at"]) is not int or not at <= proof["at"] <= now() <= at + 8
                or type(proof["mac"]) is not str
                or not hmac.compare_digest(proof["mac"], mac(key, "odisseu-scope/responder-v2",
                                                           *identity, proof["at"], nonce))):
            raise fail()
        send(req)
        raw = receive_authenticated_line(s, responder, LIMIT, eof=True)
    r = json.loads(raw, object_pairs_hook=object_no_duplicates)
    if (type(r) is not dict or set(r) != {"ok", "window", "origin", "candidate", "nonce", "at", "groups", "mac"}
            or r["ok"] is not True or tuple(r[k] for k in fields[:3]) != identity[:3]
            or r["nonce"] != nonce or type(r["at"]) is not int or not at <= r["at"] <= now() <= at + 8):
        raise fail()
    ids = r["groups"]
    if (type(ids) is not list or not 1 <= len(ids) <= 300
            or any(type(x) is not str or not GROUP.fullmatch(x) for x in ids)
            or ids != sorted(set(ids)) or type(r["mac"]) is not str
            or not hmac.compare_digest(r["mac"], mac(key, "odisseu-scope/response-preflight-v1",
                                                      *identity, r["at"], nonce, ",".join(ids)))):
        raise fail()
    return ids


def read_stable_scope(*, path, key_path, peers, context):
    """Root-local consumer. peers and context must reread the official host state.
    Return IDs for protected enrollment only; do not serialize this to the panel.
    """
    try:
        if os.geteuid() != 0 or not hasattr(socket, "SO_PEERCRED"):
            raise fail()
        opener, responder = peers()
        if (any(type(p) is not tuple or len(p) != 3 or any(type(x) is not int or x < 0 for x in p)
                or p[0] <= 1 for p in (opener, responder)) or opener[0] == responder[0]):
            raise fail()
        uid = responder[1]
        identity = context()
        patterns = (r"[a-z0-9-]{4,80}", r"[a-f0-9]{64}", r"[a-f0-9]{40}",
                    r"sha256:[a-f0-9]{64}", r"sha256:[a-f0-9]{64}", r"[a-f0-9]{64}")
        if (uid <= 0
                or type(identity) is not tuple or len(identity) != len(patterns)
                or any(type(x) is not str or not re.fullmatch(p, x) for x, p in zip(identity, patterns))
                or identity[3] == identity[4]):
            raise fail()
        p = Path(path)
        if not p.is_absolute() or p.name != "announcement-scope.sock" or p.resolve(strict=True) != p:
            raise fail()
        directory, node = p.parent.lstat(), p.lstat()
        if (not stat.S_ISDIR(directory.st_mode) or not stat.S_ISSOCK(node.st_mode)
                or directory.st_uid != uid or node.st_uid != uid
                or stat.S_IMODE(directory.st_mode) != 0o700 or stat.S_IMODE(node.st_mode) != 0o600):
            raise fail()
        key = read_key(key_path, uid)
        now = lambda: int(time.time())
        first = _read(p, key, opener, responder, identity, now)
        second = _read(p, key, opener, responder, identity, now)
        if (first != second or peers() != (opener, responder) or context() != identity
                or (p.lstat().st_dev, p.lstat().st_ino) != (node.st_dev, node.st_ino)):
            raise fail()
        return tuple(first)
    except (TypeError, ValueError, OSError, AttributeError, KeyError, OverflowError, struct.error):
        raise fail() from None
