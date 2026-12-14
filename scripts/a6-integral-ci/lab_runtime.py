"""CI-only rehearsal: real OCI/runtime, real handoff/SCM creds, disposable state.
Synthetic WhatsApp scope and network isolation are explicit; Docker runs the real probe.
No production secrets, endpoints, scope, SSH, or authorization.
"""
import hashlib,http.client,json,os,re,shutil,socket,subprocess,tarfile,time
from pathlib import Path
import first_origin_backend as backend
from first_origin_driver import FirstOriginDriver,LIVE,READER_PARK,ROLLBACK_PARK,SOURCE_PARK,Intent
from first_origin_probe import ORIGIN,LEGACY_RB,LEGACY_DIGEST
from native_scope_session import Session
from a6_release_scope_reader import read_stable_scope
from linux_fence_flags import flags, IMMUTABLE

HOST=Path("/run/odisseu-release-scope-reader-1a9b909")
UNIT="odisseu-a6-scope-opener.service"
JVM="odisseu-a6-ci-jvm"
TX="b"*48
REQ="e"*64
context=("ci-isolated-a6","a"*64,"e9403a04715ca3ba6e7c67be638d805b262a6c6a","sha256:"+"1"*64,"sha256:"+"2"*64,"3"*64)

def cmd(*a,timeout=50):
    return subprocess.check_output(a,text=True,timeout=timeout).strip()
def dock(*a):return cmd("docker",*a)
def inspect(n):
    p=subprocess.run(["docker","inspect","--type","container",n],capture_output=True,text=True,timeout=12)
    if p.returncode:
        if "No such" in p.stderr:return None
        raise RuntimeError("docker-inspection-unavailable")
    return json.loads(p.stdout)[0]
def image(n):return json.loads(dock("image","inspect",n))[0]
def state(n):return inspect(n)["State"]
def modefile(p,b,m=0o600,owner=0):
    p.write_bytes(b);p.chmod(m);os.chown(p,owner,owner)
def ident(row):
    return row["Id"],row["Image"],row["State"]["Pid"],row["State"]["StartedAt"]

class API:
    def __init__(self,mapping):
        self.mapping=mapping;self.mutations=[]
    def request(self,verb,path,missing=False,timeout=12):
        mat=re.fullmatch(r"/containers/([^/]+)/(.*)",path)
        if not mat:raise AssertionError("unexpected-api-path")
        n,op=mat.groups()
        if verb=="GET" and op=="json":
            r=inspect(n)
            if r is None and not missing:raise AssertionError("missing-exact-container")
            return r
        if verb!="POST" or n not in self.mapping or op not in {
             "start","stop?t=10","rename?name="+LIVE,"rename?name="+READER_PARK,"rename?name="+SOURCE_PARK}:
            raise AssertionError("out-of-range-fixture-operation")
        self.mutations.append((n,op))
        if op=="start":dock("start",n)
        elif op.startswith("stop"):dock("stop","--time","10",n)
        else:dock("rename",n,op.split("=",1)[1].lstrip("/"))
        return True

class TimedServer:
    def __init__(self,s,measure):self.s=s;self.measure=measure
    def settimeout(self,x):self.s.settimeout(x)
    def accept(self):
        peer,address=self.s.accept()
        measure=self.measure
        class Peer:
            def __enter__(self):return self
            def __exit__(self,*_):peer.close()
            def settimeout(self,x):peer.settimeout(x)
            def getsockopt(self,*a):return peer.getsockopt(*a)
            def recv(self,*a):
                result=peer.recv(*a)
                measure["readerRequestNs"]=time.monotonic_ns()
                time.sleep(6)
                return result
            def sendmsg(self,*a):
                result=peer.sendmsg(*a)
                measure["descriptorSentNs"]=time.monotonic_ns()
                return result
        return Peer(),address
    def close(self):self.s.close()

def owned_source(p):
    return p.exists() and p.stat().st_uid==os.geteuid()
def wait_for(pred,name,sec=18):
    end=time.monotonic()+sec
    while time.monotonic()<end:
        v=pred()
        if v:return v
        time.sleep(.1)
    raise AssertionError(name)

SPEC=json.loads(Path('scripts/a6-integral-ci/reader-definition.json').read_text())
HC=SPEC['healthcheck']
assert hashlib.sha256(json.dumps(HC,sort_keys=True,separators=(',',':')).encode()).hexdigest()=="8a5a7cc402ec88a5d1a19e29b80de591c2c69be06f6134c31606ebe0b097a3d2"

def create_reader(ref,name,paths,env,attach_health=True):
    """Use the real Docker API so Test remains CMD, not a shell probe."""
    class Docker(http.client.HTTPConnection):
        def connect(self):
            self.sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
            self.sock.settimeout(20)
            self.sock.connect('/run/docker.sock')
    fixed={x:'' for x in SPEC['environmentNames']}
    fixed.update(env)
    b=dict(Image=ref, Entrypoint=SPEC['entrypoint'],Cmd=SPEC['cmd'],User=SPEC['user'],
        WorkingDir=SPEC['workdir'],StopTimeout=SPEC['stopTimeout'],
        Labels={k:'isolated-example' for k in SPEC['labels']},
        Env=[k+'='+v for k,v in sorted(fixed.items())],
        HostConfig=dict(NetworkMode='none',Privileged=False,AutoRemove=False,
                        RestartPolicy=SPEC['restart'],CapDrop=['ALL'],
                        SecurityOpt=['no-new-privileges:true'],Mounts=paths))
    if attach_health:b['Healthcheck']=HC
    conn=Docker('localhost',timeout=20)
    try:
        conn.request('POST','/containers/create?name='+name,json.dumps(b),
                     headers={'Content-Type':'application/json'})
        resp=conn.getresponse()
        assert resp.status==201,'isolated-reader-create-refused'
        return json.loads(resp.read(65536))['Id']
    finally:conn.close()

def reader_definition(row):
    c=row['Config'];h=row['HostConfig']
    return (c.get('Healthcheck')==HC and c['Entrypoint']==SPEC['entrypoint']
        and (c.get('Cmd') or None)==SPEC['cmd'] and c['WorkingDir']==SPEC['workdir']
        and c['User']==SPEC['user'] and c.get('StopTimeout')==SPEC['stopTimeout']
        and h['RestartPolicy']==SPEC['restart'] and h['NetworkMode']=='none'
        and sorted(c['Labels'])==SPEC['labels']
        and sorted(a.split('=',1)[0] for a in c['Env'] if a.split('=',1)[0] not in
          {'NODE_OPTIONS','WHATSAPP_TRANSPORT'})==SPEC['environmentNames']
        and sorted((a['Destination'],a['RW'],a['Type']) for a in row['Mounts']
          if a['Destination']!='/run/a6-ci-provider.cjs')==sorted(map(tuple,SPEC['mounts'])))

def start_inert(ref,name,flags):
    return dock("create","--name",name.lstrip("/"),"--network","none","--user","1000:1000",
                *flags,"--entrypoint","/bin/sh",ref,"-c","exec sleep 3600")

def start_real_node(ref,name,flags,session):
    return dock("create","--name",name.lstrip("/"),"--network","none","--user","1000:1000",
               "--mount",f"type=bind,source={session},target=/app/.wwebjs_auth_a6_cutover",
               "--env","WHATSAPP_TRANSPORT=disabled","--env","HEALTH_BIND_HOST=127.0.0.1",
               "--env","RELEASE_ANNOUNCEMENT_CONTROL_PATH=/app/data/validated-release/control.json",
               *flags,ref)
def real_ready(cid,timeout=75):
    s=wait_for(lambda:(x if (x:=state(cid).get("Health",{})).get("Status")=="healthy" else None),
               "docker-node-health-not-confirmed",sec=timeout)
    assert s['Log'] and s['Log'][-1]['ExitCode']==0
    parsed=json.loads(s['Log'][-1]['Output'])
    assert parsed["whatsapp"]=="DISABLED" and parsed["status"]=="ok"
    return "ready"
def clear_fence(d,p):
    for q in (p,d):
        f=os.open(q,os.O_RDONLY|os.O_NOFOLLOW)
        try:
            if flags(f)&IMMUTABLE:flags(f,flags(f)&~IMMUTABLE)
        finally:os.close(f)
def run(case,refs,base):
    d=base/("case-"+case);d.mkdir(mode=0o755)
    g=d/"guard";g.mkdir(mode=0o755)
    modefile(g/"announcer-resume.lock",b"",0o644)
    modefile(g/"ready",b"fixture\n",0o644)
    dat=d/"data";dat.mkdir(mode=0o755)
    control=dat/"validated-release";control.mkdir(mode=0o700);os.chown(control,1000,1000)
    cj=control/"control.json"
    modefile(cj,b'{"version":1,"state":"open","reason":"ci-fixture","updatedAt":"2026-12-14T00:00:00Z"}\n',owner=1000)
    key=d/"key";modefile(key,bytes(range(32)),0o400,1000)
    fixture=d/"fixture.cjs"
    modefile(fixture,b"""if (process.argv[1] && process.argv[1].endsWith('/target/main.js')) {
const s=require('/app/scripts/lib/release-scope-reader.cjs').startFromEnv({
 env:process.env,isReady:()=>true,getGroups:async()=>[String(12345)+'@g.us']
});
if(!s)throw Error('missing exact-reader service');
console.log('ci-scope-provider-ready');
// Do not replace /app/target/main.js; let the real HTTP-only application run.
}
""",0o444)
    assert not HOST.exists()
    HOST.mkdir(mode=0o700);os.chown(HOST,1000,1000)
    common=["--cap-drop","ALL","--security-opt","no-new-privileges:true"]
    common+=["--mount",f"type=bind,source={dat},target=/app/data"]
    common+=["--mount",f"type=bind,source={g},target=/run/odisseu-announcer-guard,readonly"]
    def mount(src,dst,ro=False,kind='bind'):
        return dict(Type=kind,Source=str(src),Target=dst,ReadOnly=ro)
    session=d/'session';session.mkdir();os.chown(session,1000,1000)
    vname='a6-exact-health-'+case
    dock('volume','create',vname)
    paths=[mount(vname,'/app/data',kind='volume'),
           mount(session,'/app/.wwebjs_auth_a6_cutover'),mount(g,'/run/odisseu-announcer-guard',True),
           mount(HOST,'/run/odisseu-release-scope-reader',True),
           mount(key,'/run/secrets/odisseu-release-scope-reader.key',True),
           mount(fixture,'/run/a6-ci-provider.cjs',True)]
    # Share the exact same data/control files between origin, reader, and rollback,
    # without ever mounting a production volume.
    volume=Path(json.loads(dock('volume','inspect',vname))[0]['Mountpoint'])
    for x in dat.iterdir():shutil.move(str(x),volume)
    os.chown(volume,1000,1000)
    dat=volume;control=dat/'validated-release';cj=control/'control.json'
    common=["--cap-drop","ALL","--security-opt","no-new-privileges:true",
            "--mount",f"type=volume,source={vname},target=/app/data",
            "--mount",f"type=bind,source={g},target=/run/odisseu-announcer-guard,readonly"]
    scope={'ODISSEU_RELEASE_SCOPE_'+k:v for k,v in zip(
       ('SOURCE_WINDOW','SOURCE_PLAN_HASH','TARGET_SHA','TARGET_NODE','TARGET_JVM','PREVIEW'),context)}
    scope.update({'ODISSEU_RELEASE_SCOPE_SOCKET':'/run/odisseu-release-scope-reader/announcement-scope.sock',
         'ODISSEU_RELEASE_SCOPE_FD':'3','ODISSEU_RELEASE_SCOPE_KEY_FILE':'/run/secrets/odisseu-release-scope-reader.key',
         'NODE_OPTIONS':'--require=/run/a6-ci-provider.cjs','WHATSAPP_TRANSPORT':'disabled',
         'PATH':'/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin',
         'HEALTH_BIND_HOST':'127.0.0.2' if case=='health-fail' else '127.0.0.1'})
    c={}
    s=None;events={}
    try:
        c["source"]=start_real_node(refs["original-node"],LIVE,common,session)
        c["jvm"]=start_inert(refs["jvm"],JVM,[])
        c["retained"]=start_inert(refs["retained-node"],LEGACY_RB,[])
        c["rollback"]=start_real_node(refs["rollback-variant"],ROLLBACK_PARK,common,session)
        c["reader"]=create_reader(refs["reader"],READER_PARK.lstrip("/"),paths,scope)
        c["missing"]=create_reader(refs["reader"],"a6-ci-reader-missing-health",paths,scope,False)
        assert not reader_definition(inspect(c["missing"])) and state(c["missing"])["Status"]=="created"
        assert reader_definition(inspect(c["reader"])),"reader-definition-compare-before-start"
        for role,n in c.items():
            r=inspect(n)
            assert r["HostConfig"]["NetworkMode"]=="none" and not r["HostConfig"]["Privileged"],"isolation-mismatch"
        assert inspect(c["source"])["Image"]==ORIGIN and inspect(c["retained"])["Image"]==LEGACY_DIGEST,"docker-export-runtime-index-drift"
        dock("start",c["source"]);dock("start",c["jvm"])
        assert real_ready(c["source"])=="ready"
        jvm_before=ident(inspect(c["jvm"]));original_before=inspect(c["source"])
        original_started=original_before["State"]["StartedAt"]
        cd=control.stat();cf=cj.stat()
        api=API({c[k] for k in ("source","reader","rollback")})
        backend.GUARD=g;backend.DATA=dat
        b=backend.Backend(api=api,pins={},hold=lambda:True,archives=None,runtime_bindings=None,
                          verify_topology=None,health=None)
        with b.lock():
            assert not b.pending()
            b.mark_pending(TX,REQ)
            rec={"sourceContainer":c["source"],"sourceStartedAt":original_started,
                 "controlDevice":cd.st_dev,"controlDirectoryInode":cd.st_ino,
                 "openControlInode":cf.st_ino,"openControlSha256":hashlib.sha256(cj.read_bytes()).hexdigest()}
            b.suspend_and_fence(rec,TX,REQ)
            def protected():
                b._marker_is(TX,REQ)
                assert flags_on(control) and flags_on(cj)
                assert json.loads(cj.read_bytes())["state"]=="suspended"
                assert not (control/"control.json.publication-inflight").exists()
                return {"hold":True,"announcer":"suspended","inflight":False,"legacyFence":True,
                        "lockHeld":True,"marker":REQ}
            ri=inspect(c["reader"])["Image"]; rb=inspect(c["rollback"])["Image"]
            intent=Intent(c["source"],c["reader"],c["rollback"],c["retained"],ri,rb,REQ)
            s=Session(protected=protected,inspect=inspect,runtime_id=c["reader"],image_id=ri)
            def prepare(cid,im):
                events["openerStartNs"]=time.monotonic_ns()
                assert s.prepare_reader(cid,im)
                events["openerClaimedNs"]=time.monotonic_ns()
                return True
            def health(role,cid):
                if role=="rollback":
                    return real_ready(cid)
                s.server=TimedServer(s.server,events)
                s.attach_started_reader(cid)
                peer=s.peers()
                assert peer[0][0]!=peer[1][0]
                wait_for(lambda:"ci-scope-provider-ready" in cmd("docker","logs",cid,timeout=8),
                         "exact-reader-provider-not-ready")
                events["readerReadyNs"]=time.monotonic_ns()
                groups=read_stable_scope(path=str(HOST/"announcement-scope.sock"),key_path=str(key),
                                         peers=s.peers,context=lambda:context)
                assert len(groups)==1
                events["twoStableAuthenticatedReadsNs"]=time.monotonic_ns()
                assert events["descriptorSentNs"]-events["readerRequestNs"]>=5_000_000_000
                wrongpid=peer[0][0]+peer[1][0]
                for wrong in (((wrongpid,1000,1000),peer[1]),(peer[0],(wrongpid,1000,1000))):
                    try:read_stable_scope(path=str(HOST/"announcement-scope.sock"),key_path=str(key),
                                          peers=lambda:wrong,context=lambda:context)
                    except ValueError:continue
                    raise AssertionError("wrong-scope-role-accepted")
                wanted={"healthy":"healthy","health-fail":"unhealthy","uncertain":"starting"}[case]
                real=wait_for(lambda: (x if (x:=state(cid).get('Health',{})).get('Status')==wanted else None),
                              "real-docker-reader-health-"+wanted,sec=425 if case=='health-fail' else 40)
                if wanted!='starting':
                    assert real.get('Log') and real['Log'][-1]['ExitCode']==(0 if wanted=='healthy' else 1)
                if wanted=='healthy':
                    response=json.loads(real['Log'][-1]['Output'])
                    assert response['status']=='ok' and response['whatsapp']=='DISABLED'
                assert reader_definition(inspect(cid))
                events['realHealth']=wanted
                return {'healthy':'ready','unhealthy':'known-unhealthy','starting':'unknown'}[wanted]
            def topo(role,row):
                assert row["Config"]["User"]=="1000:1000" and row["HostConfig"]["NetworkMode"]=="none"
                mounts={v["Destination"]:v["RW"] for v in row["Mounts"]}
                assert mounts.get("/run/odisseu-announcer-guard") is False
                if role=="reader":
                    assert mounts.get("/run/odisseu-release-scope-reader") is False
                    assert mounts.get("/run/secrets/odisseu-release-scope-reader.key") is False
                return True
            driver=FirstOriginDriver(api,intent,protected,topo,health,prepare_reader=prepare)
            if case=="uncertain":
                try:driver.run_once()
                except ValueError as e:assert str(e)=="first-origin-recovery-pending"
                else:raise AssertionError("unknown-health-accepted")
                before=list(api.mutations)
                try:driver.run_once()
                except ValueError as e:assert str(e)=="first-origin-driver-reuse"
                else:raise AssertionError("pending-replayed")
                assert b.pending() and before==api.mutations
            else:
                assert driver.run_once()==("completed" if case=="healthy" else "rolled-back")
            expected=c["rollback"] if case=="health-fail" else c["reader"]
            assert inspect(LIVE.lstrip("/"))["Id"]==expected
            assert not state(c["retained"])["Running"]
            assert ident(inspect(c["jvm"]))==jvm_before
            assert [k for k,v in api.mutations if v=="start"]==([c["reader"],c["rollback"]] if case=="health-fail" else [c["reader"]])
            # Isolated single-use restoration: no historic or candidate substitute permitted.
            assert not state(c["source"])["Running"] and inspect(c["source"])["Name"]=="/"+SOURCE_PARK
            assert inspect(LIVE.lstrip("/"))["Id"]==expected and b.pending()
            dock("stop","--time","10",expected)
            dock("rename",expected,"ci-a6-restored-exact-staged")
            dock("rename",c["source"],LIVE.lstrip("/"))
            assert protected()["announcer"]=="suspended"
            dock("start",c["source"])
            assert real_ready(c["source"])=="ready" and inspect(LIVE.lstrip("/"))["Id"]==c["source"]
            assert ident(inspect(c["jvm"]))==jvm_before
            os.rename(g/"recovery-pending",d/"archived-marker")
            assert not b.pending()
            print(json.dumps({"case":case,"milestonesNs":events,"readerRoleAuthenticated":True,
                "scopeReadsEqual":2,"originalRestored":True,"jvmUnchanged":True,
                "historicRollbackStarted":False,"simulatedSends":0,"productionAdmitted":False},sort_keys=True),flush=True)
    finally:
        if s is not None:
            for x in (s.server,s.listener):
                if x is not None:x.close()
        cmd("systemctl","stop",UNIT)
        clear_fence(control,cj)
        for cid in c.values():
            subprocess.run(["docker","rm","-f",cid],check=False,capture_output=True,timeout=30)
        for endpoint in ("announcement-scope.sock","opener-claim.sock","handoff.sock"):
            (HOST/endpoint).unlink(missing_ok=True)
        HOST.rmdir()
        dock('volume','rm',vname)

def flags_on(path):
    n=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
    try:return flags(n)&IMMUTABLE==IMMUTABLE
    finally:os.close(n)

def main(root,roles):
    assert os.geteuid()==0
    assert os.environ.get("A6_CI_INTEGRATION")=="github-hosted-isolated"
    refs={}
    for role,_,_,member,man,export,cfg in roles:
        source=root/(role+".tar")
        if member.endswith(".tar.gz"):
            msg=dock("load","-i",str(source))
            match=re.fullmatch(r"Loaded image: ([\w./:@-]+)",msg)
            assert match,"unexpected-load-output"
            refs[role]=match[1]
            assert image(refs[role])["Id"]=="sha256:"+export,"loaded-image-export-drift"
        else:
            lay=root/(role+"-layout");lay.mkdir()
            with tarfile.open(source) as t:t.extractall(lay,filter="data")
            idx=lay/"index.json";row=json.loads(idx.read_text())
            assert row["manifests"][0]["digest"]=="sha256:"+man
            tag="a6-ci-"+role
            row["manifests"][0]["annotations"]={"io.containerd.image.name":"docker.io/library/"+tag+":exact",
                                                 "org.opencontainers.image.ref.name":"exact"}
            idx.write_text(json.dumps(row))
            packed=root/(role+"-tagged.tar")
            with tarfile.open(packed,"w") as t:
                for n in ("oci-layout","index.json","blobs"):t.add(lay/n,arcname=n)
            cmd("ctr","--namespace","moby","images","import","--base-name","docker.io/library/"+tag,str(packed))
            refs[role]=tag+":exact"
        proof=image(refs[role])
        assert (proof.get("Descriptor") or {}).get("digest") in ("sha256:"+man,"sha256:"+str(export),None)
    for case in ("healthy","health-fail","uncertain"):run(case,refs,root)
