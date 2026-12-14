"""Disposable rehearsals with the exact reader + rollback OCI and native Docker driver."""
import array,fcntl,json,os,socket,struct,subprocess,sys,time
from pathlib import Path
from first_origin_driver import FirstOriginDriver, Intent, LIVE, LEGACY_RB, ORIGIN, LEGACY_DIGEST, READER_PARK, ROLLBACK_PARK
from native_scope_handoff import deliver,HOST,READER,RUNTIME,HANDOFF
# Independent read-only Docker HTTP transport reused; this file's main must not import its CLI.
import http.client

assert os.environ["RUNNER_ENVIRONMENT"]=="github-hosted" and os.environ["GITHUB_REPOSITORY"]=="caioclavico/zapbot"
assert os.environ["GITHUB_REF"]=="refs/heads/ci/a6-exact-operational-pair-20261214"
base=Path(sys.argv[1])
guard=base/"guard"
guard.mkdir()
for name in ("announcer-resume.lock","ready","recovery-pending"):
    (guard/name).write_text("fixture")
key=base/"read-key"
key.write_bytes(bytes(32));os.chown(key,1000,1000);key.chmod(0o400)
assert not HOST.exists()
HOST.mkdir(mode=0o700);os.chown(HOST,1000,1000)
ids={}
manifests={r:(base/r/"manifest").read_text().strip() for r in ("reader","rollback")}
image_ids={r:(base/r/"container-id").read_text().strip() for r in ("reader","rollback")}
expected_env=dict(SOCKET=READER,KEY_FILE="/run/secrets/odisseu-release-scope-reader.key",FD="3",
    SOURCE_WINDOW="fixture-window",SOURCE_PLAN_HASH="1"*64,TARGET_SHA="2"*40,
    TARGET_NODE="sha256:"+"3"*64,TARGET_JVM="sha256:"+"4"*64,PREVIEW="5"*64)
for role in ("source","retained"):
    image_ids[role]=subprocess.check_output(["docker","image","inspect",f"a6-pair-{role}:fixture","--format","{{.Id}}"],text=True).strip()

class Connection(http.client.HTTPConnection):
    def connect(self):
        self.sock=socket.socket(socket.AF_UNIX)
        self.sock.settimeout(self.timeout)
        self.sock.connect("/run/docker.sock")
class Api:
    def __init__(self):self.calls=[]
    def request(self,method,path,missing=False,timeout=15):
        hint,action=path.removeprefix("/containers/").split("/",1)
        if method=="POST":
            assert hint in ids.values() and hint!=ids["retained"]
            self.calls.append((hint,action))
        q=Connection("localhost",timeout=timeout)
        try:
            q.request(method,path)
            r=q.getresponse();raw=r.read(1048577)
            if r.status==404 and missing:return None
            assert r.status==(200 if method=="GET" else 204),(path,r.status)
        finally:q.close()
        if method=="POST":return True
        d=json.loads(raw);role=next(k for k,v in ids.items() if v==d["Id"])
        assert d["Image"]==image_ids[role]
        if role in manifests:
            assert d["ImageManifestDescriptor"]["digest"]==manifests[role]
        else:
            d["Image"]=ORIGIN if role=="source" else LEGACY_DIGEST
        return d
api=Api()

def docker(*args):
    return subprocess.check_output(["docker",*args],text=True).strip()
def begin_opener():
    jail=base/"view"
    mount=jail/RUNTIME.lstrip("/")
    mount.mkdir(parents=True)
    subprocess.run(["mount","--bind",str(HOST),str(mount)],check=True)
    a,b=socket.socketpair(socket.AF_UNIX,socket.SOCK_SEQPACKET)
    pid=os.fork()
    if pid==0:
        try:
            a.close();os.chroot(jail);os.chdir("/")
            os.setgroups([]);os.setgid(1000);os.setuid(1000);os.umask(0o177)
            with socket.socket(socket.AF_UNIX) as s:
                s.bind(READER);s.listen()
                b.sendmsg([b"L"],[(socket.SOL_SOCKET,socket.SCM_RIGHTS,array.array("i",[s.fileno()]))])
                b.recv(1)
            os._exit(0)
        except OSError as e:
            print(json.dumps(dict(phase="opener",errno=e.errno)),flush=True)
            os._exit(5)
    b.close();a.settimeout(5)
    frame,anc,extra,_=a.recvmsg(1,socket.CMSG_SPACE(4))
    assert frame==b"L" and len(anc)==1 and not extra&socket.MSG_CTRUNC
    assert anc[0][:2]==(socket.SOL_SOCKET,socket.SCM_RIGHTS)
    fd,=struct.unpack("i",anc[0][2])
    return pid,a,socket.socket(fileno=fd),mount

def make(role,name):
    args=["create","--name",name,"--network","none","--read-only","--cap-drop","ALL",
          "--security-opt","no-new-privileges","--user","1000:1000",
          "--tmpfs","/tmp:rw,mode=1777",
          "--tmpfs","/app/data:rw,mode=0700,uid=1000,gid=1000",
          "--tmpfs","/app/.wwebjs_auth:rw,mode=0700,uid=1000,gid=1000",
          "--env","RELEASE_ANNOUNCER_ENABLED=false"]
    if role in manifests:
        args+=["--mount",f"type=bind,src={guard},dst=/run/odisseu-announcer-guard,readonly"]
    if role=="reader":
        args+=["--mount",f"type=bind,src={HOST},dst={RUNTIME},readonly",
               "--mount",f"type=bind,src={key},dst={expected_env['KEY_FILE']},readonly"]
        for k,v in expected_env.items():args+=["-e",f"ODISSEU_RELEASE_SCOPE_{k}={v}"]
    ids[role]=docker(*args,image_ids[role])

def wait_process(cid,needle):
    end=time.monotonic()+8
    while time.monotonic()<end:
        d=api.request("GET","/containers/"+cid+"/json");st=d["State"]
        pid=st["Pid"]
        if st["Running"] and pid>1:
            children=Path(f"/proc/{pid}/task/{pid}/children")
            try:eligible=[pid]+[int(x) for x in children.read_text().split()]
            except FileNotFoundError:eligible=[pid]
            for actual in eligible:
                try:
                    args=Path(f"/proc/{actual}/cmdline").read_bytes().split(b"\0")
                    uid=[x for x in Path(f"/proc/{actual}/status").read_text().splitlines() if x.startswith("Uid:")][0].split()
                    if (needle in args and uid[1:]==["1000"]*4 and
                        os.path.samefile(f"/proc/{actual}/exe",f"/proc/{pid}/root/usr/local/bin/node")):
                        return actual
                except (FileNotFoundError,IndexError):pass
        else:
            raise ValueError("operational-container-exited-before-app: "+str(st.get("ExitCode")))
        time.sleep(.12)
    raise ValueError("operational-node-main-not-observed")

def verify(role,row):
    cfg=row["HostConfig"]
    mounts={m["Destination"]:m for m in row["Mounts"]}
    need_guard=mounts.get("/run/odisseu-announcer-guard",{})
    if not (cfg["ReadonlyRootfs"] and cfg["NetworkMode"]=="none" and row["Config"]["User"]=="1000:1000" and
        not cfg["Privileged"] and not cfg.get("CapAdd") and need_guard.get("RW") is False and
        need_guard.get("Source")==str(guard)):return False
    if role=="reader":
        return (row["Path"]=="/app/scripts/lib/docker-scope-bootstrap" and
                mounts[RUNTIME]["Source"]==str(HOST) and mounts[RUNTIME]["RW"] is False and
                mounts[expected_env["KEY_FILE"]]["Source"]==str(key) and mounts[expected_env["KEY_FILE"]]["RW"] is False)
    return role=="rollback" and row["ImageManifestDescriptor"]["digest"]==manifests["rollback"]

opener=None
try:
    for role,name in (("source",LIVE),("reader",READER_PARK),("rollback",ROLLBACK_PARK),("retained",LEGACY_RB)):
        make(role,name)
    docker("start",ids["source"])
    opener=begin_opener()
    op,keep,fd,mount=opener
    with socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET) as broker, (guard/"announcer-resume.lock").open("rb") as lk:
        broker.bind(str(HANDOFF));broker.listen(2);os.chown(HANDOFF,1000,1000);os.chmod(HANDOFF,0o600)
        fcntl.flock(lk,fcntl.LOCK_EX|fcntl.LOCK_NB)
        def held():
            return not lk.closed and (guard/"recovery-pending").is_file()
        def protected():
            assert held()
            return dict(hold=True,announcer="suspended",inflight=False,legacyFence=True,lockHeld=True,marker="e"*64)
        def health(role,cid):
            if role=="reader":
                peers=deliver(server=broker,listener=fd,expected_id=cid,image_id=image_ids["reader"],opener_pid=op,
                              inspect=lambda x:api.request("GET","/containers/"+x+"/json"),held=held)
                result=wait_process(cid,b"/app/target/main.js")
                assert result==peers["nodePid"] and op!=result
                print(json.dumps(dict(readerManifest=manifests["reader"],realApplicationExec=True,privateAlias=True,
                                operatorSignature=False,network="none",data="fixture-only")),flush=True)
                return "known-unhealthy"  # Explicit fault injection to exercise only corrected rollback.
            wait_process(cid,b"target/main.js")
            print(json.dumps(dict(rollbackManifest=manifests["rollback"],realApplicationExec=True,
                                  serviceHealthConfirmed=False,network="none")),flush=True)
            return "starting"  # Do not call a process without WhatsApp data healthy.
        intent=Intent(ids["source"],ids["reader"],ids["rollback"],ids["retained"],image_ids["reader"],image_ids["rollback"],"e"*64)
        driver=FirstOriginDriver(api,intent,protected,verify,health)
        try:driver.run_once()
        except ValueError as e:
            assert str(e)=="first-origin-recovery-pending",str(e)
        else:raise AssertionError("fixture must not claim production readiness")
        assert api.request("GET","/containers/"+LIVE+"/json")["Id"]==ids["rollback"]
        assert [ci for ci,action in api.calls if action=="start"]==[ids["reader"],ids["rollback"]]
        assert not api.request("GET","/containers/"+ids["retained"]+"/json")["State"]["Running"]
        assert held()
        print(json.dumps(dict(exactRolePair=True,rollbackStarted=True,knownReaderFailureInjected=True,
                             rollbackStatus="starting",outcome="recovery-pending",legacyStarted=False,
                             actualWhatsAppScopeRead=False,productionAdmitted=False)),flush=True)
finally:
    for cid in ids.values():
        subprocess.run(["docker","rm","-f",cid],stdout=subprocess.DEVNULL,check=False)
    if opener:
        op,keep,fd,mount=opener
        keep.close();fd.close();os.waitpid(op,0)
        subprocess.run(["umount",str(mount)],check=False)
    for f in (HOST/"handoff.sock",HOST/"announcement-scope.sock"):
        f.unlink(missing_ok=True)
    HOST.rmdir()
