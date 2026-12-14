"""Unprivileged service: retain the scope listener outside the executor lifetime."""
import array
import os
import socket
import stat
import struct
from pathlib import Path

ROOT=Path("/run/odisseu-release-scope-reader")
READER=ROOT/"announcement-scope.sock"
CLAIM=ROOT/"opener-claim.sock"
CRED=struct.Struct("3i")

def require(condition,code):
    if not condition:raise RuntimeError(code)

def main():
    require(os.getuid()==os.geteuid()==os.getgid()==os.getegid()==1000,"scope-opener-uid")
    root=ROOT.lstat()
    require(ROOT.resolve(strict=True)==ROOT and stat.S_ISDIR(root.st_mode)
            and root.st_uid==root.st_gid==1000 and stat.S_IMODE(root.st_mode)==0o700,
            "scope-opener-directory")
    require(not os.path.lexists(READER) and not os.path.lexists(CLAIM),"scope-opener-existing-endpoint")
    os.umask(0o177)
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as listener, \
         socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET) as control:
        listener.bind(str(READER));listener.listen(8)
        control.bind(str(CLAIM));control.listen(8)
        claimed=False
        # Never accept scope connections in this process. The Node owns queries.
        # Keep the descriptor and credential-bearing opener process alive.
        while True:
            peer,_=control.accept()
            with peer:
                peer.settimeout(2)
                pid,uid,gid=CRED.unpack(peer.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,CRED.size))
                if pid<=1 or uid!=0 or gid!=0 or claimed:
                    continue
                try:request=peer.recv(2)
                except TimeoutError:continue
                if request!=b"C":continue
                claimed=True  # An ambiguous transfer never opens a second claim.
                try:
                    sent=peer.sendmsg([b"L"],[(socket.SOL_SOCKET,socket.SCM_RIGHTS,
                      array.array("i",[listener.fileno()]))])
                    require(sent==1,"scope-opener-indeterminate-transfer")
                except OSError:
                    # Retain opener and listener, but do not issue a second claim.
                    continue

if __name__=="__main__":main()
