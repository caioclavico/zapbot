"""Executed inside the isolated fixture on the host PID namespace. No IDs on stdout."""
import hashlib
import hmac
import json
import re
import secrets
import socket
import struct
import sys
import time
from pathlib import Path

fields = ("window", "origin", "candidate", "nodeDigest", "jvmDigest", "preview")
group = re.compile(r"[0-9]{5,24}(?:-[0-9]{5,24})?@g\.us\Z")
creds = struct.Struct("3i")
cfg = json.load(sys.stdin)
assert set(cfg) == set(fields) | {"nodePid", "openerPid"}
receiver = (int(cfg["nodePid"]), 1000, 1000)
opener = (int(cfg["openerPid"]), 1000, 1000)
context = tuple(cfg[k] for k in fields)
key = Path("/lab/keys/odisseu-release-scope-reader.key").read_bytes()
assert len(key) == 32

def mac(*parts):
    return hmac.new(key, "\n".join(map(str, parts)).encode("ascii"), hashlib.sha256).hexdigest()

def receive(sock, max_size):
    data = bytearray()
    while not data.endswith(b"\n"):
        text, anc, flags, _ = sock.recvmsg(max_size + 1 - len(data), socket.CMSG_SPACE(creds.size))
        assert text and not flags & (socket.MSG_CTRUNC | socket.MSG_TRUNC)
        assert len(anc) == 1 and anc[0][:2] == (socket.SOL_SOCKET, socket.SCM_CREDENTIALS)
        assert creds.unpack(anc[0][2]) == receiver
        data.extend(text)
        assert len(data) <= max_size
    assert data.count(b"\n") == 1
    return json.loads(data)

def read():
    at, nonce = int(time.time()), secrets.token_hex(24)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(3)
        conn.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
        conn.connect("/run/odisseu-release-scope-reader/announcement-scope.sock")
        assert creds.unpack(conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, creds.size)) == opener
        def send(op, domain):
            body = {"op":op, **dict(zip(fields, context)), "at":at, "nonce":nonce,
                    "mac":mac(domain,*context,at,nonce)}
            conn.sendall(json.dumps(body,separators=(",",":")).encode("ascii") + b"\n")
        send("release-scope-authenticate-v2","odisseu-scope/authenticate-v2")
        p = receive(conn, 512)
        assert set(p) == {"op", "nonce", "at", "mac"}
        assert p["op"] == "release-scope-responder-v2" and p["nonce"] == nonce and at <= p["at"] <= at+8
        assert hmac.compare_digest(p["mac"],mac("odisseu-scope/responder-v2",*context,p["at"],nonce))
        send("release-scope-read-v1","odisseu-scope/request-preflight-v1")
        p = receive(conn, 16384)
        assert p.get("ok") is True, "lab-scope-reader-refused"
        assert (p["window"],p["origin"],p["candidate"],p["nonce"]) == (*context[:3],nonce) and at <= p["at"] <= at+8
        groups = p["groups"]
        assert type(groups) is list and 0 < len(groups) <= 300 and groups == sorted(set(groups))
        assert all(type(g) is str and group.fullmatch(g) for g in groups)
        assert hmac.compare_digest(p["mac"],mac("odisseu-scope/response-preflight-v1",*context,p["at"],nonce,",".join(groups)))
        return {"count":len(groups),"scope":mac("odisseu-scope/lab-baseline-v1",*context,",".join(groups))}

a,b=read(),read()
assert a == b, "lab-scope-reads-divergent"
print(json.dumps(a,separators=(",",":")))
