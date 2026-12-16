"""Root client for the additive unit running the unchanged official opener."""
import array
import hashlib
import os
from pathlib import Path
import re
import socket
import stat
import struct
import subprocess

from same_node_opener_lifecycle import UNIT
from same_object_enrollment import hex64, require

ROOT=Path("/run/odisseu-release-scope-reader-1a9b909")
CLAIM=ROOT/"opener-claim.sock"
FRAGMENT=Path("/etc/systemd/system")/UNIT
ADDRESS="/run/odisseu-release-scope-reader/announcement-scope.sock"
CREDS=struct.Struct("3i")
NAMES=("MainPID","ActiveState","SubState","UnitFileState","FragmentPath","InvocationID",
       "DropInPaths","NeedDaemonReload")

class Client:
    def __init__(self, *, unit_hash, lane_live):
        require(hex64(unit_hash),"same-node-client-unit-hash")
        self.unit_hash,self.lane_live=unit_hash,lane_live

    def observe(self):
        from scope_opener_client import Opener, _identity, _socket
        require(os.geteuid()==0 and self.lane_live() is True,"same-node-client-lane-unproved")
        f=FRAGMENT.lstat()
        require(FRAGMENT.resolve(strict=True)==FRAGMENT and stat.S_ISREG(f.st_mode) and f.st_uid==0 and
                f.st_nlink==1 and not f.st_mode&0o022 and 0<f.st_size<=8192 and
                hashlib.sha256(FRAGMENT.read_bytes()).hexdigest()==self.unit_hash,
                "same-node-client-unit-divergent")
        r=subprocess.run(["/usr/bin/systemctl","show","--no-pager",
              *[f"--property={n}" for n in NAMES],UNIT],cwd="/",env={"PATH":"/usr/bin:/bin","LANG":"C"},
              capture_output=True,text=True,encoding="ascii",timeout=3)
        require(r.returncode==0 and len(r.stdout)<4096,"same-node-client-systemd-unavailable")
        lines=r.stdout.splitlines()
        fields=dict(line.split("=",1) for line in lines)
        require(len(lines)==len(fields) and set(fields)==set(NAMES) and
                fields["ActiveState"]=="active" and fields["SubState"]=="running" and
                fields["UnitFileState"] in ("static","disabled") and fields["FragmentPath"]==str(FRAGMENT)
                and not fields["DropInPaths"] and fields["NeedDaemonReload"]=="no" and
                re.fullmatch("[0-9a-f]{32}",fields["InvocationID"]) and
                fields["MainPID"].isdigit() and int(fields["MainPID"])>1,
                "same-node-client-unit-not-current")
        pid=int(fields["MainPID"])
        ticks,boot=_identity(pid)
        dev,ino=_socket(ROOT/"announcement-scope.sock")
        return Opener(pid,ticks,boot,fields["InvocationID"],dev,ino)

    def claim(self, *, held, expected):
        from scope_opener_client import _socket
        require(held() is True and self.observe()==expected,"same-node-client-claim-unbound")
        pin=_socket(CLAIM)
        with socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET) as s:
            s.settimeout(3);s.connect(str(CLAIM))
            require(CREDS.unpack(s.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,CREDS.size))==
                    (expected.pid,1000,1000) and _socket(CLAIM)==pin and held() is True,
                    "same-node-client-peer-divergent")
            s.sendall(b"C")
            size=array.array("i").itemsize
            data,anc,flags,_=s.recvmsg(2,socket.CMSG_SPACE(size),socket.MSG_CMSG_CLOEXEC)
            fds=[];listener=None
            try:
                for level,typ,payload in anc:
                    if (level,typ)==(socket.SOL_SOCKET,socket.SCM_RIGHTS):
                        a=array.array("i")
                        a.frombytes(payload[:len(payload)//size*size]);fds.extend(a)
                require(data==b"L" and len(anc)==len(fds)==1 and
                        not flags&(socket.MSG_CTRUNC|socket.MSG_TRUNC),
                        "same-node-client-descriptor-refused")
                listener=socket.socket(fileno=fds[0]);fds.pop()
                require(listener.getsockname()==ADDRESS and
                        listener.getsockopt(socket.SOL_SOCKET,socket.SO_TYPE)==socket.SOCK_STREAM and
                        listener.getsockopt(socket.SOL_SOCKET,socket.SO_ACCEPTCONN)==1 and
                        held() is True and self.observe()==expected,"same-node-client-claimed-descriptor-drift")
                result=listener;listener=None
                return result
            finally:
                if listener is not None:listener.close()
                for fd in fds:os.close(fd)
