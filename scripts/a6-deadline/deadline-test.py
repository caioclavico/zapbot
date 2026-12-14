"""Disposable real Docker OCI test, no outbound network and no WhatsApp data."""
import array
import errno
import os
from pathlib import Path
import socket
import subprocess
import time

host=Path("/run/odisseu-release-scope-reader")
assert not os.path.lexists(host);host.mkdir(mode=0o755)

def docker(*args, timeout=30):
    return subprocess.check_output(["docker",*args],text=True,timeout=timeout).strip()

def scenario(label,image,success,delay=6.0):
    broker=host/"handoff.sock";target=host/"announcement-scope.sock"
    server=socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET)
    listener=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
    server.bind(str(broker));os.chmod(broker,0o666);server.listen(1);server.settimeout(10)
    listener.bind(str(target));listener.listen(4)
    c=docker("create","--name","a6-deadline-"+label,"--network","none","--user","1000:1000",
             "--mount",f"type=bind,source={host},target={host},readonly", image)
    try:
        docker("start",c)
        peer,_=server.accept()
        with peer:
            assert peer.recv(1)==b"S"
            started=time.monotonic()
            time.sleep(delay)
            if success:
                assert peer.sendmsg([b"L"],[(socket.SOL_SOCKET,socket.SCM_RIGHTS,array.array("i",[listener.fileno()]))])==1
                end=time.monotonic()+9
                while time.monotonic()<end:
                    logs=subprocess.run(["docker","logs",c],capture_output=True,text=True)
                    if "scope-bootstrap: descriptor-authenticated" in logs.stderr:break
                    time.sleep(.15)
                else:raise AssertionError("new OCI did not report authenticated descriptor")
                assert time.monotonic()-started>=delay
                print(f"{label}: exact OCI authenticated descriptor after {delay:.1f}s; isolated from network")
            else:
                try:peer.sendmsg([b"L"],[(socket.SOL_SOCKET,socket.SCM_RIGHTS,array.array("i",[listener.fileno()]))])
                except BrokenPipeError:pass
                else:raise AssertionError("expected EPIPE from expired original OCI")
                assert docker("wait",c)=="43"
                print(f"{label}: exact old OCI returned 43 and broker got EPIPE after intentional {delay:.1f}s delay")
    finally:
        docker("rm","-f",c)
        server.close();listener.close()
        broker.unlink();target.unlink()

if __name__=="__main__":
    import sys
    scenario("old",sys.argv[1],False)
    scenario("corrected",sys.argv[2],True)
    host.rmdir()
