"""Disposable Docker CI only. Not a production enrollment or launcher."""
import array
import json
import os
import socket
import struct
import subprocess
import sys
import time
from pathlib import Path
from a6_release_scope_reader import read_stable_scope

def docker(*args):
    return subprocess.check_output(["docker",*args],text=True).strip()

scope = Path("/run/odisseu-release-scope-reader")
key = Path(sys.argv[2])
image = sys.argv[1]
expected_id, expected_manifest = sys.argv[3:5]
sockpath=scope/"announcement-scope.sock"
handoff=scope/"handoff.sock"
vals=("fixture-window", "1"*64, "2"*40, "sha256:"+"3"*64, "sha256:"+"4"*64, "5"*64)
env=dict(zip(("SOURCE_WINDOW","SOURCE_PLAN_HASH","TARGET_SHA","TARGET_NODE","TARGET_JVM","PREVIEW"),vals))
env.update(SOCKET=str(sockpath),KEY_FILE="/run/secrets/odisseu-release-scope-reader.key",FD="3")

def measure():
    a,b=socket.socketpair(socket.AF_UNIX,socket.SOCK_SEQPACKET)
    opener=os.fork()
    if opener==0:
        a.close()
        os.setgroups([]); os.setgid(1000); os.setuid(1000); os.umask(0o177)
        srv=socket.socket(socket.AF_UNIX)
        srv.bind(str(sockpath)); srv.listen(8)
        b.sendmsg([b"L"],[(socket.SOL_SOCKET,socket.SCM_RIGHTS,array.array("i",[srv.fileno()]))])
        b.recv(1)
        os._exit(0)
    b.close()
    a.settimeout(5)
    data,items,flags,_=a.recvmsg(1,socket.CMSG_SPACE(4))
    assert data==b"L" and len(items)==1 and not flags&socket.MSG_CTRUNC
    assert items[0][:2]==(socket.SOL_SOCKET,socket.SCM_RIGHTS)
    fd,=struct.unpack("i",items[0][2])
    broker=socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET)
    broker.bind(str(handoff)); broker.listen(8); broker.settimeout(10)
    os.chown(handoff,1000,1000); os.chmod(handoff,0o600)
    cid=None
    try:
        # Reject the same UID from outside the selected container without yielding an FD.
        fake=os.fork()
        if fake==0:
            os.setgroups([]);os.setgid(1000);os.setuid(1000)
            with socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET) as s:
                s.settimeout(3);s.connect(str(handoff));s.sendall(b"S")
                assert s.recv(1)==b""
            os._exit(0)
        with broker.accept()[0] as s:
            assert struct.unpack("3i",s.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))==(fake,1000,1000)
            assert s.recv(1)==b"S"  # deliberately no selected container yet
        assert os.waitpid(fake,0)[1]==0
        args=[]
        for k,v in env.items():
            args+=["-e","ODISSEU_RELEASE_SCOPE_"+k+"="+v]
        cid=docker("run","-d","--pull","never","--network","none","--read-only","--cap-drop","ALL",
                   "--security-opt","no-new-privileges","--user","1000:1000",
                   "--mount",f"type=bind,src={scope},dst={scope},readonly",
                   "--mount",f"type=bind,src={key},dst={env['KEY_FILE']},readonly",
                   "--entrypoint","/app/scripts/lib/docker-scope-bootstrap",*args,image)
        def attestation():
            d=json.loads(docker("inspect",cid))[0]
            assert d["Id"]==cid and d["Image"]==expected_id and d["Config"]["User"]=="1000:1000"
            assert d["State"]["Running"] and not d["HostConfig"].get("Init")
            assert d.get("ImageManifestDescriptor", {}).get("digest") == expected_manifest
            assert d["HostConfig"]["NetworkMode"]=="none" and d["HostConfig"]["ReadonlyRootfs"]
            assert d["Path"]=="/app/scripts/lib/docker-scope-bootstrap"
            assert {(x["Source"],x["Destination"],x["RW"]) for x in d["Mounts"]}=={
                (str(scope),str(scope),False),(str(key),env["KEY_FILE"],False)}
            pid=d["State"]["Pid"]
            pid_start=Path(f"/proc/{pid}/stat").read_text().rsplit(")",1)[1].split()[19]
            return pid,pid_start
        reader,epoch=attestation()
        with broker.accept()[0] as s:
            s.settimeout(3)
            assert s.recv(1)==b"S"
            assert struct.unpack("3i",s.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))==(reader,1000,1000)
            assert attestation()==(reader,epoch)
            s.sendmsg([b"L"],[(socket.SOL_SOCKET,socket.SCM_RIGHTS,array.array("i",[fd]))])
        node_expected="/usr/local/bin/node"
        deadline=time.monotonic()+3
        while time.monotonic()<deadline and not os.path.samefile(f"/proc/{reader}/exe",f"/proc/{reader}/root{node_expected}"):
            time.sleep(.04)
        assert os.path.samefile(f"/proc/{reader}/exe",f"/proc/{reader}/root{node_expected}")
        def peers():
            assert attestation()==(reader,epoch)
            assert os.path.samefile(f"/proc/{reader}/exe",f"/proc/{reader}/root{node_expected}")
            return (opener,1000,1000),(reader,1000,1000)
        assert len(read_stable_scope(path=str(sockpath),key_path=str(key),peers=peers,context=lambda:vals))==1
        assert docker("logs",cid).count("GROUP-CALL")==2
        print(json.dumps({"docker":True,"oci_config_exact":True,"opener_and_responder_distinct":opener!=reader,
                          "same_uid_wrong_receiver_rejected":True,"groupConsultations":2,
                          "scopeMountReadOnly":True,"noProductionData":True}))
    finally:
        if cid:
            try:
                print(docker("logs",cid).replace("GROUP-CALL","fixture-query"),file=sys.stderr)
            finally:
                docker("rm","-f",cid)
        broker.close();os.close(fd);a.close();os.waitpid(opener,0)

measure()
