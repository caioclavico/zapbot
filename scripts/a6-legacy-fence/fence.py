"""Prove only the old origin write fence using a disposable ext4 filesystem."""
import errno,hashlib,json,os,signal,subprocess,sys,time
from pathlib import Path
from guard_candidate import arm_fixture, FenceError

base,src=map(Path,sys.argv[1:3])
node=sys.argv[3]
parent=base/"disk"/"validated-release"
control=parent/"control.json"
alias=base/"alias"/"control.json"
guard=base/"disk"/"guard"
pending=guard/"recovery-pending"
marker=control.with_name(control.name+".publication-inflight")
fixture_dir=src/"probe.cjs"
uid=1000
def cmd(*args,**kw):return subprocess.run(args,check=True,**kw)
def legacy(p,op):
    return subprocess.run(["setpriv","--reuid=1000","--regid=1000","--clear-groups",
                           node,str(fixture_dir),str(p),op],capture_output=True,text=True)
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def inode(p):return (p.stat().st_dev,p.stat().st_ino)
def attr(p):return subprocess.check_output(["lsattr","-d",p],text=True).split()[0]
def durable(p):
    with p.open("rb") as f:os.fsync(f.fileno())
    fd=os.open(p.parent,os.O_RDONLY|os.O_DIRECTORY)
    try:os.fsync(fd)
    finally:os.close(fd)
def deny(f):
    try:f()
    except OSError as exc:
        assert exc.errno in (errno.EPERM,errno.EACCES),exc
    else:raise AssertionError("unexpected write through fence")
def attacks():
    for p in [control,alias]:
        for op,expected in [("resume",{"EPERM","EACCES"}),("initialize-open",{"EPERM","EACCES","control_already_exists"}),("publication",{"publication_suspended"})]:
            r=legacy(p,op)
            assert r.returncode==1 and json.loads(r.stdout)["code"] in expected,(op,r.stdout,r.stderr)
    deny(lambda:alias.write_text("synthetic replacement"))
    deny(lambda:alias.unlink())
    deny(lambda:alias.with_name("new-intent").touch())
    deny(lambda:parent.rename(parent.with_name("renamed")))
parent.mkdir(mode=0o700)
os.chown(parent,uid,uid)
guard.mkdir(mode=0o700)
(guard/"announcer-resume.lock").touch(mode=0o600)
r=legacy(control,"setup")
assert r.returncode==0,r.stderr
assert json.loads(r.stdout)["state"]=="suspended" and not marker.exists()
cmd("mount","--bind",parent,alias.parent)
before=digest(control); identities=(control.stat().st_ino,parent.stat().st_ino)
assert inode(control)==inode(alias)
# Hold a writer opened before the fence. This remains at synthetic fixture scope.
old_fd=os.open(control,os.O_WRONLY)
read,write=os.pipe()
pid=os.fork()
if pid==0:
    os.close(read)
    def ready():
        os.write(write,b"Y")
        while True:time.sleep(60)
    arm_fixture(host_path=parent, reader_alias=alias.parent, guard=guard,
                transaction="a"*48, after_armed=ready)
    os._exit(3)
os.close(write)
assert os.read(read,1)==b"Y"
os.close(read)
attacks()
deny(lambda:os.pwrite(old_fd,b"X",0))
os.close(old_fd)
os.kill(pid,signal.SIGKILL)
assert os.waitpid(pid,0)[1]==signal.SIGKILL
cmd("umount",alias.parent)
cmd("umount",base/"disk")
cmd("mount","-o","loop,nosuid,nodev,noexec",base/"fixture.ext4",base/"disk")
cmd("mount","--bind",parent,alias.parent)
assert inode(control)==inode(alias)
assert (control.stat().st_ino,parent.stat().st_ino)==identities
assert all("i" in attr(p) for p in (control,parent))
assert digest(control)==before and not marker.exists()
assert json.loads(pending.read_text())["phase"]=="fence-installing"
attacks()
try:
    arm_fixture(host_path=parent, reader_alias=alias.parent, guard=guard,
                transaction="a"*48, after_armed=lambda:(_ for _ in ()).throw(AssertionError("replayed fence")))
except FenceError as error:
    assert str(error)=="legacy-fence-recovery-pending",str(error)
else:
    raise AssertionError("unexpected restart of pending transaction")
print(json.dumps(dict(filesystem="ext4",legacyRoutesRefused=6,aliasesShareInode=True,
                      preopenedWriterBlocked=True,afterSIGKILLAndRemount="suspended",
                      pendingStillPresent=True,simulatedSends=0,productionTouched=False)))
