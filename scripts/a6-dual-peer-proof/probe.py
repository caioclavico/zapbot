import json
import os
import socket
import stat
import sys
import time
import select
from pathlib import Path
from a6_release_scope_reader import read_stable_scope

root, src = sys.argv[1:3]
directory = "/run/odisseu-release-scope-reader"
pathname = directory + "/announcement-scope.sock"
key = "/run/secrets/odisseu-release-scope-reader.key"
vals = ("fixture-window", "1"*64, "2"*40, "sha256:"+"3"*64, "sha256:"+"4"*64, "5"*64)
env = dict(zip(("ODISSEU_RELEASE_SCOPE_SOURCE_WINDOW","ODISSEU_RELEASE_SCOPE_SOURCE_PLAN_HASH",
    "ODISSEU_RELEASE_SCOPE_TARGET_SHA","ODISSEU_RELEASE_SCOPE_TARGET_NODE",
    "ODISSEU_RELEASE_SCOPE_TARGET_JVM","ODISSEU_RELEASE_SCOPE_PREVIEW"),vals))
env.update(ODISSEU_RELEASE_SCOPE_SOCKET=pathname,ODISSEU_RELEASE_SCOPE_KEY_FILE=key,
           ODISSEU_RELEASE_SCOPE_FD="3")

def privilege_drop():
    os.setgroups([])
    os.setgid(1000)
    os.setuid(1000)

def channel():
    return socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)

def make_listener(name):
    import array
    supervisor, child = channel()
    pid = os.fork()
    if pid == 0:
        try:
            supervisor.close()
            os.chroot(root)
            os.chdir("/")
            privilege_drop()
            srv = socket.socket(socket.AF_UNIX)
            os.umask(0o177)
            srv.bind(name)
            srv.listen(8)
            child.sendmsg([b"L"], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i",[srv.fileno()]))])
            child.recv(1)
            os._exit(0)
        except BaseException:
            os._exit(4)
    child.close()
    supervisor.settimeout(3)
    msg, anc, flags, _ = supervisor.recvmsg(1, socket.CMSG_SPACE(4))
    assert msg == b"L" and not flags and len(anc) == 1
    level, kind, payload = anc[0]
    assert (level,kind)==(socket.SOL_SOCKET,socket.SCM_RIGHTS)
    files = array.array("i")
    files.frombytes(payload)
    assert len(files)==1
    return pid, supervisor, files[0]

def run_reader(fd):
    read, write = os.pipe()
    pid = os.fork()
    if pid == 0:
        try:
            os.dup2(write, 1)
            if fd is not None:
                os.dup2(fd,3,inheritable=True)
            else:
                try: os.close(3)
                except OSError: pass
            os.chroot(root)
            os.chdir("/app")
            privilege_drop()
            os.execve("/usr/local/bin/node",["node","/app/dual-scope-probe.cjs"],env)
        except BaseException:
            os._exit(5)
    os.close(write)
    return pid, read

def exercise(case):
    import subprocess, signal
    mountpoint = root+directory
    sockname = pathname if case != "wrong-descriptor" else directory+"/different.sock"
    opener, channel, fd = make_listener(sockname)
    try:
        subprocess.run(["mount","-o","remount,bind,ro",mountpoint],check=True)
        new = Path(root+directory+"/write-test")
        try:
            new.touch()
            raise AssertionError("socket directory not read-only")
        except OSError as err:
            import errno
            assert err.errno == errno.EROFS
        pid, stdout = run_reader(None if case == "missing-descriptor" else fd)
        try:
            time.sleep(.5)
            roles = ((opener if case!="wrong-opener" else os.getpid(),1000,1000),
                     (pid if case!="wrong-responder" else os.getpid(),1000,1000))
            query_ok = False
            if case in ("accepted","wrong-opener","wrong-responder"):
                try:
                    ids=read_stable_scope(path=root+pathname,key_path=root+key,peers=lambda:roles,context=lambda:vals)
                    query_ok = len(ids)==1
                except ValueError:
                    if case=="accepted":
                        import traceback
                        traceback.print_exc()
            else:
                ended=os.waitpid(pid,os.WNOHANG)
                assert ended[0]==pid,("reader must have exited",case)
            if case=="accepted" and not query_ok:
                (ended,status)=os.waitpid(pid,os.WNOHANG)
                print(json.dumps({"readerExited":bool(ended),"readerExitStatus":status if ended else None}),flush=True)
            assert query_ok == (case=="accepted"),case
        finally:
            try: os.kill(pid,signal.SIGTERM)
            except ProcessLookupError: pass
            try: os.waitpid(pid,0)
            except ChildProcessError: pass
        with os.fdopen(stdout,"rb") as f:
            calls=f.read().count(b"GROUP-CALL")
        assert calls==(2 if case=="accepted" else 0),(case,calls)
        return {"case":case,"accepted":query_ok,"groupConsultations":calls,"readOnly":True}
    finally:
        os.close(fd)
        channel.close()
        os.waitpid(opener,0)
        subprocess.run(["mount","-o","remount,bind,rw",mountpoint],check=True)
        os.unlink(root+sockname)

for case in ("accepted","wrong-opener","wrong-responder","wrong-descriptor","missing-descriptor"):
    print(json.dumps(exercise(case)),flush=True)
