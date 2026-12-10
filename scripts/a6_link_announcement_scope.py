"""Client for the officially enrolled local announcement scope, never a sender."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import socket
import stat
import struct
import time

from a6_link_executor_readiness import SHA

GROUP = re.compile(r"[0-9]{5,24}(?:-[0-9]{5,24})?@g\.us")
WINDOW = re.compile(r"[a-z0-9-]{4,80}")
HEX64 = re.compile(r"[a-f0-9]{64}")
MAX_FRAME = 20480


def fail():
    return ValueError("canonical-announcement-scope-provider-unavailable")


def _mac(key, *parts):
    return hmac.new(key, "\n".join(map(str, parts)).encode("ascii"), hashlib.sha256).hexdigest()


def _read_key(path, owner):
    path = Path(path)
    if not path.is_absolute() or path.resolve(strict=True) != path:
        raise fail()
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        s = os.fstat(f.fileno())
        if (not stat.S_ISREG(s.st_mode) or s.st_uid not in {0, owner}
                or s.st_nlink != 1 or stat.S_IMODE(s.st_mode) != 0o400 or s.st_size != 32):
            raise fail()
        key = f.read(33)
        if len(key) != 32:
            raise fail()
        return key


def _object(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise fail()
        out[k] = v
    return out


def local_active_group_reader(*, read_plan, socket_path, key_path, coordinator_uid=1000,
                              clock=lambda: int(time.time())):
    """Create a reader for the registered source; each call is a new signed read."""
    if type(coordinator_uid) is not int or coordinator_uid < 0:
        raise fail()

    def query():
        try:
            plan, origin = read_plan()
            window = plan.get("window")
            if (not isinstance(window, str) or not WINDOW.fullmatch(window)
                    or not isinstance(origin, str) or not HEX64.fullmatch(origin)
                    or plan.get("sha") == SHA):
                raise fail()
            saved = dict(plan)
            p = Path(socket_path)
            if not p.is_absolute() or p.name != "announcement-scope.sock" or p.resolve(strict=True) != p:
                raise fail()
            st = p.lstat()
            parent = p.parent.lstat()
            if (not stat.S_ISSOCK(st.st_mode) or st.st_uid != coordinator_uid
                    or stat.S_IMODE(st.st_mode) != 0o600
                    or not stat.S_ISDIR(parent.st_mode) or parent.st_uid != coordinator_uid
                    or stat.S_IMODE(parent.st_mode) != 0o700):
                raise fail()
            key = _read_key(key_path, coordinator_uid)
            at = clock()
            if type(at) is not int:
                raise fail()
            nonce = secrets.token_hex(24)
            body = {"op":"scope-read-v1", "window":window, "origin":origin,
                    "candidate":SHA, "at":at, "nonce":nonce,
                    "mac":_mac(key,"odisseu-scope/request-v1",window,origin,SHA,at,nonce)}
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                client.settimeout(3)
                client.connect(str(p))
                if not hasattr(socket, "SO_PEERCRED"):
                    raise fail()
                _, peer_uid, _ = struct.unpack("3i", client.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
                if peer_uid != coordinator_uid:
                    raise fail()
                client.sendall(json.dumps(body, separators=(",", ":"), ensure_ascii=True).encode("ascii") + b"\n")
                with client.makefile("rb") as f:
                    line = f.readline(MAX_FRAME + 1)
                    if not line.endswith(b"\n") or len(line) > MAX_FRAME or f.read(1):
                        raise fail()
            r = json.loads(line, object_pairs_hook=_object)
            if (type(r) is not dict or set(r) != {"ok","window","origin","candidate","nonce","at","groups","mac"}
                    or r["ok"] is not True or (r["window"],r["origin"],r["candidate"],r["nonce"]) !=
                    (window,origin,SHA,nonce) or type(r["at"]) is not int or type(r["mac"]) is not str):
                raise fail()
            g = r["groups"]
            now = clock()
            if (not at <= r["at"] <= now <= at+8
                    or type(g) is not list or not 1 <= len(g) <= 300
                    or any(type(x) is not str or not GROUP.fullmatch(x) for x in g)
                    or g != sorted(set(g))
                    or not HEX64.fullmatch(r["mac"]) or not hmac.compare_digest(r["mac"],
                        _mac(key,"odisseu-scope/response-v1",window,origin,SHA,r["at"],nonce,",".join(g)))
                    or read_plan() != (saved, origin)):
                raise fail()
            return g
        except (OSError, ValueError, AttributeError, TypeError, KeyError, OverflowError):
            raise fail() from None
    return query
