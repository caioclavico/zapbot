"""Operational candidate for a one-shot local Descriptor transfer.

Its caller must hold the claimed maintenance transaction lock. The namespace
helper must be root-installed, and is not exposed via sudo or arbitrary argv.
"""
import array
import os
import socket
import stat
import struct
from pathlib import Path

# Must match the approved three separate RO mounts and the Node ABI.
HOST=Path("/run/odisseu-release-scope-reader-1a9b909")
RUNTIME="/run/odisseu-release-scope-reader"
READER=RUNTIME+"/announcement-scope.sock"
HANDOFF=HOST/"handoff.sock"
CRED=struct.Struct("3i")

def need(p,code):
    if not p:raise ValueError(code)

def _socket_identity(path, uid, mode):
    st=path.lstat()
    need(stat.S_ISSOCK(st.st_mode) and st.st_uid==st.st_gid==uid
         and stat.S_IMODE(st.st_mode)==mode and st.st_nlink==1,"scope-socket-identity-drift")
    return st.st_dev,st.st_ino

def _start_state(row, expected_id, image_id):
    d=row["State"];cfg=row["Config"]
    need(row["Id"]==expected_id and row["Image"]==image_id and d["Running"] is True
         and cfg.get("User")=="1000:1000" and row["HostConfig"].get("Privileged") is False
         and not row["HostConfig"].get("CapAdd"),"scope-handoff-runtime-drift")
    need(type(d["Pid"]) is int and d["Pid"]>1 and type(d["StartedAt"]) is str,
         "scope-handoff-pid-invalid")
    return d["Pid"],d["StartedAt"]

def deliver(*,server,listener,expected_id,image_id,opener_pid,inspect,held):
    """Pass one endpoint only to the pinned Docker init; return opener and receiver.

    The listener is created in the approved private mount view. It must stay
    open during this call; Node validates the inherited endpoint in its own RO view.
    """
    need(os.geteuid()==0 and held() is True and type(opener_pid) is int and opener_pid>1,
         "scope-handoff-root-or-lock")
    need(listener.getsockname()==READER and listener.getsockopt(socket.SOL_SOCKET,socket.SO_TYPE)==socket.SOCK_STREAM
         and listener.getsockopt(socket.SOL_SOCKET,socket.SO_ACCEPTCONN)==1,"scope-handoff-listener-divergent")
    source=_socket_identity(HOST/"announcement-scope.sock",1000,0o600)
    own=_socket_identity(HANDOFF,1000,0o600)
    expected=_start_state(inspect(expected_id),expected_id,image_id)
    need(expected[0]!=opener_pid,"scope-handoff-roles-collide")
    server.settimeout(3)
    peer,_=server.accept()
    with peer:
        peer.settimeout(2)
        actual=CRED.unpack(peer.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,CRED.size))
        need(actual==(expected[0],1000,1000) and peer.recv(2)==b"S","scope-handoff-peer-denied")
        need(_start_state(inspect(expected_id),expected_id,image_id)==expected and
             _socket_identity(HOST/"announcement-scope.sock",1000,0o600)==source and
             _socket_identity(HANDOFF,1000,0o600)==own and held() is True,"scope-handoff-fast-drift")
        n=peer.sendmsg([b"L"],[(socket.SOL_SOCKET,socket.SCM_RIGHTS,array.array("i",[listener.fileno()]))])
        need(n==1,"scope-handoff-transfer-indeterminate")
    return {"openerPid":opener_pid,"nodePid":expected[0],"nodeStartedAt":expected[1],"socketInode":source}
