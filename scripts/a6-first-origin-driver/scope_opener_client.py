"""Root consumer of the fixed systemd opener; never starts units implicitly."""
from dataclasses import dataclass
import os
from pathlib import Path
import re
import socket
import stat
import struct
import subprocess

HOST=Path("/run/odisseu-release-scope-reader-1a9b909")
SOCKET=HOST/"announcement-scope.sock"
CLAIM=HOST/"opener-claim.sock"
RUNTIME_ADDRESS="/run/odisseu-release-scope-reader/announcement-scope.sock"
UNIT="odisseu-a6-scope-opener.service"
FRAGMENT="/etc/systemd/system/"+UNIT
CRED=struct.Struct("3i")
PROPERTIES=("MainPID","ActiveState","SubState","UnitFileState","FragmentPath","InvocationID")

@dataclass(frozen=True)
class Opener:
    pid:int
    start_ticks:int
    boot_id:str
    invocation_id:str
    socket_device:int
    socket_inode:int

def need(condition,code):
    if not condition:raise ValueError(code)

def _socket(path):
    s=path.lstat()
    need(stat.S_ISSOCK(s.st_mode) and s.st_uid==s.st_gid==1000 and s.st_nlink==1 and
         stat.S_IMODE(s.st_mode)==0o600,"scope-opener-endpoint-mismatch")
    return (s.st_dev,s.st_ino)

def _identity(pid):
    root=Path("/proc")/str(pid)
    raw=(root/"stat").read_text(encoding="ascii")
    fields=raw.rsplit(")",1)[1].split()
    need(fields[0] not in ("Z","X"),"scope-opener-not-live")
    owners=(root/"status").read_text().splitlines()
    for k in ("Uid:","Gid:"):
        row=next((v.split()[1:] for v in owners if v.startswith(k)),[])
        need(row==["1000"]*4,"scope-opener-process-role")
    boot=Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip()
    need(re.fullmatch(r"[a-f0-9-]{36}",boot) and fields[19].isdigit() and int(fields[19])>0,
         "scope-opener-process-identity")
    return int(fields[19]),boot

def observe():
    need(os.geteuid()==0,"scope-opener-root-required")
    s=Path(FRAGMENT).lstat()
    need(stat.S_ISREG(s.st_mode) and s.st_uid==0 and not s.st_mode&0o022 and
         Path(FRAGMENT).resolve(strict=True)==Path(FRAGMENT),"scope-opener-unit-unprotected")
    r=subprocess.run(["/usr/bin/systemctl","show","--no-pager",*[f"--property={k}" for k in PROPERTIES],UNIT],
        cwd="/", env={"PATH":"/usr/bin:/bin","LANG":"C"},capture_output=True,encoding="ascii",timeout=3)
    need(r.returncode==0 and len(r.stdout)<2048,"scope-opener-systemd-unavailable")
    values=dict(row.split("=",1) for row in r.stdout.splitlines() if "=" in row)
    need(set(values)==set(PROPERTIES) and values["ActiveState"]=="active" and values["SubState"]=="running"
         and values["UnitFileState"] in ("static","disabled") and values["FragmentPath"]==FRAGMENT
         and values["MainPID"].isdigit() and int(values["MainPID"])>1
         and re.fullmatch(r"[a-f0-9]{32}",values["InvocationID"]),"scope-opener-unit-divergent")
    pid=int(values["MainPID"])
    dev,ino=_socket(SOCKET)
    ticks,boot=_identity(pid)
    return Opener(pid,ticks,boot,values["InvocationID"],dev,ino)

def claim(*,held,expected):
    """Get the connected descriptor under the existing signed maintenance lock."""
    need(held() is True and observe()==expected,"scope-opener-claim-before-lock-or-identity")
    before=_socket(CLAIM)
    fd=None;result=None
    with socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET) as c:
        c.settimeout(3)
        c.connect(str(CLAIM))
        need(CRED.unpack(c.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,CRED.size))==
             (expected.pid,1000,1000) and _socket(CLAIM)==before,"scope-opener-claim-peer-mismatch")
        c.sendall(b"C")
        raw,anc,flags,_=c.recvmsg(2,socket.CMSG_SPACE(4),socket.MSG_CMSG_CLOEXEC)
        # Close descriptors on every malformed or stale reply before refusing.
        try:
            descriptors=[]
            for level,kind,data in anc:
                if (level,kind)==(socket.SOL_SOCKET,socket.SCM_RIGHTS):
                    need(len(data)%4==0,"scope-opener-bad-descriptor-frame")
                    descriptors.extend(struct.unpack("i"*(len(data)//4),data))
            need(raw==b"L" and len(anc)==1 and len(descriptors)==1 and
                 not flags&(socket.MSG_CTRUNC|socket.MSG_TRUNC),"scope-opener-no-authorized-descriptor")
            fd=descriptors.pop()
            result=socket.socket(fileno=fd);fd=None
            need(result.getsockname()==RUNTIME_ADDRESS and
                 result.getsockopt(socket.SOL_SOCKET,socket.SO_TYPE)==socket.SOCK_STREAM and
                 result.getsockopt(socket.SOL_SOCKET,socket.SO_ACCEPTCONN)==1 and held() is True and
                 observe()==expected,"scope-opener-descriptor-identity-changed")
            return result
        except BaseException:
            if result is not None:result.close()
            if fd is not None:os.close(fd)
            raise
        finally:
            for left in descriptors:os.close(left)

def require_live(expected):
    need(observe()==expected,"scope-opener-changed-or-dead")
    return expected.pid
