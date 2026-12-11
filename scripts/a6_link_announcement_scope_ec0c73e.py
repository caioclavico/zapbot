"""Candidate-bound local read-only scope client; never submits or signs a receipt."""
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

import a6_node_authorization_ec0c73e as v2
import a6_node_authorization_trust_ec0c73e as trust
import a6_node_operational_registry as registry

SHA = v2.SHA
DIGESTS = v2._digests()


def _health_binding(raw, bundle, *, at, window, origin, attest):
    proof = v2._decode(raw, line=True, code="scope-health-format")
    checked = v2._age(proof, at, v2.HEALTH_MAX_AGE, code="scope-health-stale")
    expected = {"sourceWindow":window, "sourcePlanHash":origin, "checkedAt":checked,
        "operation":"isolated-health-check", "productionChanged":False,
        "purpose":"odisseu-isolated-candidate-health-v1", "sha":SHA, "version":v2.VERSION,
        "sourceBuildRun":v2.BUILD, "sourceArtifactZips":v2._zips(),
        "verified":{s:{"digest":d,"health":"healthy"} for s,d in DIGESTS.items()}}
    digest = hashlib.sha256(raw).hexdigest()
    if raw != registry._bytes(expected) + b"\n" or attest(raw, bundle, workflow=v2.WORKFLOW,
        sourceRef=v2.REF, workflowCommit=trust.HEALTH_WORKFLOW_COMMIT,
        subjectSha256=digest, now=at) is not True:
        raise fail()
    return digest, checked


def local_active_group_reader(*, read_plan, socket_path, key_path, health_raw, health_bundle,
                              coordinator_uid=1000):
    return _reader(read_plan=read_plan,socket_path=socket_path,key_path=key_path,
        health_raw=health_raw,health_bundle=health_bundle,coordinator_uid=coordinator_uid,
        clock=lambda:int(time.time()),attest=trust._sigstore)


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


def _reader(*, read_plan, socket_path, key_path, health_raw, health_bundle,
            coordinator_uid, clock, attest, coordinator_pid=None):
    """Create a reader for the registered source; each call is a new signed read."""
    if (type(coordinator_uid) is not int or coordinator_uid < 0
            or coordinator_pid is not None and (type(coordinator_pid) is not int or coordinator_pid < 1)):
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
            health_sha, health_at = _health_binding(health_raw, health_bundle, at=at,
                                                  window=window, origin=origin, attest=attest)
            at = clock()
            if type(at) is not int or not 0 <= at-health_at < v2.HEALTH_MAX_AGE:
                raise fail()
            nonce = secrets.token_hex(24)
            identity = (window, origin, SHA, DIGESTS["node"], DIGESTS["jvm"], v2.MANIFEST,
                        health_sha, health_at)
            body = {"op":"scope-read-ec0c73e-v1", "window":window, "origin":origin,
                    "candidate":SHA, "nodeDigest":DIGESTS["node"], "jvmDigest":DIGESTS["jvm"],
                    "manifest":v2.MANIFEST, "healthSha":health_sha, "healthAt":health_at,
                    "at":at, "nonce":nonce,
                    "mac":_mac(key,"odisseu-scope/request-ec0c73e-v1",*identity,at,nonce)}
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                client.settimeout(3)
                client.connect(str(p))
                if not hasattr(socket, "SO_PEERCRED"):
                    raise fail()
                peer_pid, peer_uid, _ = struct.unpack("3i", client.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
                if peer_uid != coordinator_uid or coordinator_pid is not None and peer_pid != coordinator_pid:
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
            if (not at <= r["at"] <= now <= at+8 or now-health_at >= v2.HEALTH_MAX_AGE
                    or type(g) is not list or not 1 <= len(g) <= 300
                    or any(type(x) is not str or not GROUP.fullmatch(x) for x in g)
                    or g != sorted(set(g))
                    or not HEX64.fullmatch(r["mac"]) or not hmac.compare_digest(r["mac"],
                        _mac(key,"odisseu-scope/response-ec0c73e-v1",*identity,r["at"],nonce,",".join(g)))
                    or read_plan() != (saved, origin)):
                raise fail()
            return g
        except (OSError, ValueError, AttributeError, TypeError, KeyError, OverflowError):
            raise fail() from None
    return query
