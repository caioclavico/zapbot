"""Narrow local control plane for the already reviewed FirstOpen primitive.

No path, Docker command, shell verb, data-plane FD or retry enters this ABI.
The installed service, not the caller, owns the handlers and directory.
"""
import base64
import binascii
import os
import socket
import stat
import struct

import environment_acceptance as a
import protected_test_first_open as first
from same_node_dispatcher import Pending

CONTROL = a.ROOT/"genesis"/"dispatcher-control.sock"
LIMIT=16384
CRED=struct.Struct("3i")

def decode(text,limit):
    a.need(isinstance(text,str) and 0<len(text)<=LIMIT, "test-control-payload-shape")
    try:
        raw=base64.b64decode(text.encode("ascii"),validate=True)
    except (UnicodeError,binascii.Error):
        raise ValueError("test-control-payload-encoding") from None
    a.need(0<len(raw)<=limit and base64.b64encode(raw).decode()==text,
           "test-control-payload-shape")
    return raw

def dispatch(raw,open_first,observe_first,prepare_baseline=None,commit_baseline=None,recovery=None):
    a.need(0<len(raw)<=LIMIT,"test-control-packet-size")
    body=a.obj(raw)
    a.need(a.enc(body)==raw,"test-control-packet-not-canonical")
    if body.get("op")=="first-open":
        a.need(set(body)=={"op","admission","signature"},"test-control-first-open-shape")
        approval=decode(body["admission"],8192)
        signature=decode(body["signature"],64)
        a.need(len(signature)==64,"test-control-first-open-signature")
        first.signed(approval)
        result=open_first(approval,signature)
    elif body.get("op")=="observe-first-open":
        a.need(set(body)=={"op","objectId"} and isinstance(body["objectId"],str) and
               first.HEX.fullmatch(body["objectId"]),"test-control-observe-shape")
        result=observe_first(body["objectId"])
    elif body.get("op") in {"prepare-paired-baseline","commit-paired-baseline"}:
        do_commit=body["op"]=="commit-paired-baseline"
        fields={"op","objectId","signature"} if do_commit else {"op","objectId"}
        a.need(set(body)==fields and isinstance(body["objectId"],str) and
               first.HEX.fullmatch(body["objectId"]),"test-control-baseline-shape")
        method=commit_baseline if do_commit else prepare_baseline
        a.need(callable(method),"test-control-baseline-not-admitted")
        if do_commit:
            signature=decode(body["signature"],64)
            a.need(len(signature)==64,"test-control-baseline-signature-shape")
            result=method(body["objectId"],signature)
        else:
            result=method(body["objectId"])
        expected="test-paired-baseline-measured-and-signed" if do_commit else "pending-test-issuer-signature"
        a.need(isinstance(result,dict) and set(result)=={"status","sha256"} and
               result["status"]==expected and first.HEX.fullmatch(result["sha256"]),
               "test-control-baseline-result-divergent")
        return a.enc(result)
    elif body.get("op") in {"register-recovery","advance-recovery","commit-renewal"}:
        a.need(recovery is not None,"test-control-recovery-not-admitted")
        op=body["op"]
        if op=="register-recovery":
            a.need(set(body)=={"op","admission","signature"},"test-control-recovery-register-shape")
            admission=decode(body["admission"],8192)
            signature=decode(body["signature"],64)
            a.need(len(signature)==64,"test-control-recovery-signature-shape")
            result=recovery.register(admission,signature)
            a.need(result=={"status":"test-recovery-registered"},"test-control-recovery-register-result")
        else:
            commit=op=="commit-renewal"
            a.need(set(body)==({"op","attempt","signature"} if commit else {"op","attempt"}) and
                   isinstance(body["attempt"],str) and first.HEX.fullmatch(body["attempt"]),
                   "test-control-recovery-attempt-shape")
            if commit:
                signature=decode(body["signature"],64)
                a.need(len(signature)==64,"test-control-renewal-signature-shape")
                result=recovery.commit(body["attempt"],signature)
                a.need(result=={"status":"test-recovery-concluded"},"test-control-recovery-commit-result")
            else:
                result=recovery.advance(body["attempt"])
                a.need(isinstance(result,dict) and set(result)=={"status","sha256"} and
                       result["status"]=="test-runtime-renewal-pending-signature" and
                       isinstance(result["sha256"],str) and first.HEX.fullmatch(result["sha256"]),
                       "test-control-recovery-advance-result")
        return a.enc(result)
    else:
        raise ValueError("test-control-verb-refused")
    a.need(result=="test-first-open-awaits-pairing","test-control-result-divergent")
    return a.enc({"status":"awaiting-test-pairing","pairingProved":False})

def handle(peer,open_first,observe_first,prepare_baseline,commit_baseline,recovery=None):
    pid,uid,gid=CRED.unpack(peer.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,CRED.size))
    a.need(pid>1 and uid==gid==0,"test-control-peer-not-root")
    peer.settimeout(3)
    raw,aux,flags,_=peer.recvmsg(LIMIT+1)
    a.need(not aux and not flags&(socket.MSG_TRUNC|socket.MSG_CTRUNC),
           "test-control-truncated-or-ancillary-refused")
    try:
        reply=dispatch(raw,open_first,observe_first,prepare_baseline,commit_baseline,recovery)
    except Pending:
        reply=a.enc({"status":"uncertain-observe-only"})
    except (ValueError,RuntimeError,KeyError,TypeError,OSError):
        reply=a.enc({"status":"refused-or-inconclusive-observe-only"})
    if peer.send(reply)!=len(reply):
        raise Pending("test-control-reply-uncertain-observe-only")

def endpoint_pin(st):
    return (st.st_dev,st.st_ino,st.st_mode,st.st_uid,st.st_gid,st.st_nlink,st.st_mtime_ns,st.st_ctime_ns)


def serve(verify_unit,open_first,observe_first,prepare_baseline,commit_baseline,recovery=None):
    verify_unit()
    a.need(os.geteuid()==os.getegid()==0,"test-control-service-not-root")
    owner=lambda st:(st.st_dev,st.st_ino,st.st_uid,st.st_gid,stat.S_IMODE(st.st_mode))
    directory=owner(a.private_dir(CONTROL.parent))
    a.need(not os.path.lexists(CONTROL),"test-control-existing-endpoint-refused")
    # No unlink or replace from an uncertain prior invocation.
    with socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET) as sock:
        sock.bind(str(CONTROL))
        node=CONTROL.lstat()
        a.need(stat.S_ISSOCK(node.st_mode) and (node.st_uid,node.st_gid)==(0,0)
               and not node.st_mode&0o077 and owner(a.private_dir(CONTROL.parent))==directory,
               "test-control-endpoint-divergent")
        sock.listen(1)
        while True:
            peer,_=sock.accept()
            with peer:
                try:
                    verify_unit()
                    a.need(endpoint_pin(CONTROL.lstat())==endpoint_pin(node) and
                           owner(a.private_dir(CONTROL.parent))==directory,"test-control-endpoint-drift")
                    handle(peer,open_first,observe_first,prepare_baseline,commit_baseline,recovery)
                except (ValueError,OSError,Pending):
                    # No redelivery or second Engine action on lost replies.
                    continue
