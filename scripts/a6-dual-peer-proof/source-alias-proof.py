"""Isolated proof of the real source/target name split; does not access the VM."""
import array,json,os,socket,stat,struct,subprocess,sys
from pathlib import Path

outer=Path(sys.argv[1]).resolve(strict=True)
outer.chmod(0o755)
source=outer/"odisseu-release-scope-reader-1a9b909"
jail=outer/"private-view"
path="/run/odisseu-release-scope-reader"
target=jail/path.lstrip("/")
sockname="announcement-scope.sock"
source.mkdir(mode=0o700)
os.chown(source,1000,1000)
target.mkdir(parents=True)
subprocess.run(["mount","--bind",str(source),str(target)],check=True)
try:
    for mode in ("literal-source-negative","private-view-positive"):
        a,b=socket.socketpair(socket.AF_UNIX,socket.SOCK_SEQPACKET)
        pid=os.fork()
        if pid==0:
            try:
                a.close()
                if mode=="private-view-positive":
                    os.chroot(jail)
                    os.chdir("/")
                    name=path+"/"+sockname
                else:
                    name=str(source/sockname)
                os.setgroups([]);os.setgid(1000);os.setuid(1000);os.umask(0o177)
                with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as server:
                    server.bind(name);server.listen(4)
                    b.sendmsg([b"L"],[(socket.SOL_SOCKET,socket.SCM_RIGHTS,array.array("i",[server.fileno()]))])
                    b.recv(1)
                os._exit(0)
            except OSError as e:
                print(f"fixture opener: errno={e.errno}, mode={mode}",file=sys.stderr,flush=True)
                os._exit(2)
        b.close();a.settimeout(3)
        try:
            frame,anc,fl,_=a.recvmsg(1,socket.CMSG_SPACE(4))
            assert frame==b"L" and len(anc)==1 and not fl&socket.MSG_CTRUNC
            assert anc[0][:2]==(socket.SOL_SOCKET,socket.SCM_RIGHTS)
            fd,=struct.unpack("i",anc[0][2])
            with socket.socket(fileno=fd) as server:
                matches=server.getsockname()==path+"/"+sockname
                assert matches==(mode=="private-view-positive")
                x=(source/sockname).stat();y=(target/sockname).stat()
                assert (x.st_dev,x.st_ino,x.st_uid,x.st_gid)==(y.st_dev,y.st_ino,1000,1000)
                assert stat.S_IMODE(x.st_mode)==0o600
                with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as client:
                    client.connect(str(source/sockname))
                    assert struct.unpack("3i",client.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))==(pid,1000,1000)
            print(json.dumps(dict(handoff=mode,expectedRuntimeAddressMatches=matches,
                                  sameSocketInode=True,correctKernelOpener=True,itemsQueried=0)),flush=True)
        finally:
            a.close()
            assert os.waitpid(pid,0)[1]==0
            (source/sockname).unlink()
finally:
    subprocess.run(["umount",str(target)],check=True)
