"""Disposable bridge: one transaction calls the real Docker fixture, never the VM."""
from contextlib import contextmanager
import fcntl,hashlib,hmac,json,os,stat,subprocess,sys,time
from pathlib import Path
from guard_candidate import FILE,IMMUTABLE,LEASE,NAME,absent,check_file,flags,identity
from transition_contract import DOMAIN,ORIGIN,ROUTES,Observation,canonical,prepare,proof_hash,execute_for_fixture

root,alias,fixture_code,guard=map(Path,sys.argv[1:5])
node=sys.argv[5]
docker_args=sys.argv[6:]
control=root/NAME
transaction="a"*48
published_digest=os.environ["A6_LAB_ARTIFACT_MANIFEST"]
profile=proof_hash({"origin":ORIGIN,"scopeReader":published_digest,"role":"isolated-docker-reader","guard":"ext4"})
binding_key=b"synthetic-admission-ci-only"
uid=1000

def legacy(op,path=control):
    codepath=fixture_code/"probe.cjs"
    r=subprocess.run(["setpriv","--reuid=1000","--regid=1000","--clear-groups",node,str(codepath),str(path),op],
                     check=False,text=True,capture_output=True)
    return r.returncode,json.loads(r.stdout)

def persist(path,record):
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_CLOEXEC|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,"wb") as out:
        out.write(canonical(record));out.flush();os.fsync(out.fileno())
    fd=os.open(path.parent,FILE|os.O_DIRECTORY)
    try:os.fsync(fd)
    finally:os.close(fd)

class Journal:
    def __init__(self):
        self.pending=guard/"recovery-pending";self.final=guard/"result"
    def existing(self,tx):
        if not self.pending.exists():return False
        assert json.loads(self.pending.read_text())["transaction"]==tx
        return True
    def reserve_durable(self,tx):
        persist(self.pending,{"transaction":tx,"state":"reserved","profile":profile})
    def complete(self,tx,res):
        assert self.existing(tx)
        persist(self.final,{"transaction":tx,"result":res})
    def consult(self,tx):
        assert self.existing(tx)
        return json.loads(self.final.read_text())["result"] if self.final.exists() else "pending"

class Backend:
    fixture_only=True
    def __init__(self,journal):
        self.j=journal;self.events=[];self.lock_fd=None;self.locks=0
    @contextmanager
    def lock(self):
        fd=os.open(guard/"announcer-resume.lock",FILE)
        try:
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            self.lock_fd=fd;self.locks+=1
            yield
        finally:
            self.lock_fd=None;os.close(fd)
    def held(self):
        assert self.lock_fd is not None
        fd=os.open(guard/"announcer-resume.lock",FILE)
        try:
            try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:return
            raise AssertionError("expected one lock already held")
        finally:os.close(fd)
    def observe(self):
        a=root.stat();b=control.stat()
        d=json.loads(control.read_text())
        return Observation(ORIGIN,"b"*64,profile,a.st_dev,b.st_ino,a.st_ino,True,
                           control.with_name(LEASE).exists(),d["state"])
    def suspend_and_drain(self):
        self.held()
        assert self.j.existing(transaction)
        code,d=legacy("suspend")
        assert code==0 and d["state"]=="suspended" and d["quiescent"] is True and d["publicationInFlight"] is False
        self.events.append("legacy-suspended")
        return control.stat().st_ino
    def arm_and_attest(self,obs,tx):
        self.held()
        assert self.j.existing(tx) and self.observe()==obs
        da=os.open(root,FILE|os.O_DIRECTORY);db=os.open(alias,FILE|os.O_DIRECTORY)
        fa=os.open(NAME,FILE,dir_fd=da);fb=os.open(NAME,FILE,dir_fd=db)
        try:
            assert identity(da)==identity(db)==(obs.control_device,obs.dir_inode)
            assert identity(fa)==identity(fb)==(obs.control_device,obs.control_inode)
            assert stat.S_IMODE(os.fstat(da).st_mode)==0o700 and os.fstat(da).st_uid==uid
            assert absent(da,LEASE);before=check_file(fa,uid)
            assert not (flags(da)|flags(fa))&IMMUTABLE
            flags(da,flags(da)|IMMUTABLE);flags(fa,flags(fa)|IMMUTABLE)
            os.fsync(fa);os.fsync(da)
            assert all(flags(x)&IMMUTABLE for x in (da,db,fa,fb))
            assert before==check_file(fb,uid) and self.observe()==obs
            for path in (control,alias/NAME):
                for op,expected in [("resume",{"EPERM","EACCES"}),("initialize-open",{"EPERM","EACCES","control_already_exists"}),("publication",{"publication_suspended"})]:
                    status,d=legacy(op,path)
                    assert status==1 and d["code"] in expected,(op,d)
        finally:
            for fd in (fa,fb,da,db):os.close(fd)
        self.events.append("legacy-fenced")
        return dict(transaction=tx,binding=proof_hash(obs.binding()),immutable=True,same_inode=True,
                    blocked_routes=ROUTES,pending=True)
    def invoke_corrected_only(self,tx):
        self.held()
        assert self.j.existing(tx) and self.events==["legacy-suspended","legacy-fenced"]
        assert self.observe().announcer=="suspended" and not self.observe().inflight
        assert (guard/"recovery-pending").exists()
        for entry in (root,control,alias,alias/NAME):
            fd=os.open(entry,FILE)
            try:assert flags(fd)&IMMUTABLE
            finally:os.close(fd)
        subprocess.run([sys.executable,*docker_args],check=True)
        assert self.observe().announcer=="suspended"
        self.events.append("corrected-docker-read-only")
        return "two-reads"

def digest(body):return hmac.digest(binding_key,body,"sha256")
j=Journal(); b=Backend(j)
status,d=legacy("prepare")
assert status==0 and d["state"]=="open" and not j.existing(transaction)
initial_inode=control.stat().st_ino
start=int(time.time())
doc={"action":"first-origin-guarded-transition","transaction":transaction,"preflight":prepare(b.observe()),
     "issuedAt":start,"expiresAt":start+120}
assert b.events==[] and b.locks==0
result=execute_for_fixture(doc,digest(DOMAIN+canonical(doc)),verify=lambda body,s:hmac.compare_digest(digest(body),s),
                           clock=lambda:int(time.time()),backend=b,journal=j)
assert result=="two-reads" and j.consult(transaction)==result
assert b.locks==1 and b.observe().control_inode!=initial_inode
assert b.events==["legacy-suspended","legacy-fenced","corrected-docker-read-only"]
print(json.dumps(dict(singleLock=True,singleDurablePendingMarker=True,docketEvents=b.events,preflightBeforeSuspend=True,
                      exactDockerManifest=published_digest,syntheticAdmission=True,performedProductionWrites=False)),flush=True)
