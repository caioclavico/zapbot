"""Authorized host entry for the exact original-Node recovery, never deploy."""
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

K="2a6c31b86a7040b75688fa02b757180e17cca526057981ed44b2ac824e1b61ae"
G=Path("/usr/local/lib/odisseu-a6/current")
def trusted_dir(p):
    for d in (p,*p.parents):
        x=d.lstat()
        if not (stat.S_ISDIR(x.st_mode) and x.st_uid==0 and not x.st_mode&0o022):
            raise ValueError("recovery-directory-unprotected")
if __name__=="__main__":
    if os.geteuid()!=0 or G.resolve(strict=True).name!=K:
        raise SystemExit("recovery-official-host-generation-mismatch")
    tool=Path(__file__).resolve(strict=True).parent
    if tool!=Path("/var/lib/odisseu-a6/first-origin-recovery-0605bf23"):
        raise SystemExit("recovery-official-tool-path-mismatch")
    for d in (tool,G.resolve()/"guarded",Path("/var/lib/odisseu-a6/installer/tools")):
        trusted_dir(d)
    sys.dont_write_bytecode=True
    sys.path[:0]=[str(tool),str(G.resolve()/"guarded"),str(G.resolve()),"/var/lib/odisseu-a6/installer/tools"]
    from gce_identity import verify
    from socket import gethostname
    verify(gethostname())

from recover_original import *
from first_origin_runtime_factory import DockerReadAndRestrictedDriver, verify_jvm_base, DATA
from execute_admission import Journal
from release_control_guard import exclusive_existing_lock, no_inflight, read_control
from linux_fence_flags import FILE, IMMUTABLE, flags, identity
from official_observations import official_hold

class Docker:
    def __init__(self):
        self.api=DockerReadAndRestrictedDriver([SOURCE,READER])
        self.legacy_api=DockerReadAndRestrictedDriver([])
    def inspect(self,n):return self.api.request("GET","/containers/"+n+"/json",missing=True)
    def jvm_ok(self):verify_jvm_base(self.api)
    def opener_ok(self):
        r=subprocess.run(["/usr/bin/systemctl","show","--no-pager","-p","ActiveState","-p","InvocationID",OPENER],
                         capture_output=True,text=True,check=False,timeout=5)
        need(r.returncode==0 and dict(x.split("=",1) for x in r.stdout.splitlines())==
             {"ActiveState":"active","InvocationID":OPENER_INVOCATION},"recovery-opener-observation-drift")
    def verify_reader_handoff(self):
        p=subprocess.run(["/usr/bin/docker","logs","--since",READER_START,READER],
           capture_output=True,check=False,timeout=12)
        raw=p.stdout+p.stderr
        need(p.returncode==0 and len(raw)<=4000000 and b"scope-bootstrap: descriptor-authenticated" in raw
             and b"scope-bootstrap: descriptor-wait-expired" not in raw and b"release_announcement_attempt" not in raw,
             "recovery-reader-handoff-or-publication-drift")
    def legacy_reader_untouched(self):
        r=self.legacy_api.request("GET","/containers/9024beb2a36c014fde9e2085ccc118278935a9f2e50ddf7a915dc7b8079b7027/json")
        need(r["Id"]=="9024beb2a36c014fde9e2085ccc118278935a9f2e50ddf7a915dc7b8079b7027"
             and r["Name"]=="/odisseu-a6-guarded-reader-staged" and r["State"]["Status"]=="exited"
             and r["State"]["Pid"]==0 and r["Image"]=="sha256:03878820d6155e28ae5d822f9e647e51608ea15d46d2364a6b5515146d1674ed",
             "recovery-legacy-reader-drift")
    def stop_failed(self):
        need(self.api.request("POST",f"/containers/{READER}/stop?t=10",timeout=20) is True,
             "recovery-stop-reader-indeterminate")
    def rename_failed(self):
        need(self.api.request("POST",f"/containers/{READER}/rename?name={FAILED}") is True,
             "recovery-failed-reader-rename-indeterminate")
    def rename_original(self):
        need(self.api.request("POST",f"/containers/{SOURCE}/rename?name={LIVE}") is True,
             "recovery-original-rename-indeterminate")
    def start_original(self):
        need(self.api.request("POST",f"/containers/{SOURCE}/start",timeout=20) is True,
             "recovery-original-start-indeterminate")

def doc(p):
    try:fd=os.open(p,FILE)
    except FileNotFoundError:return None
    with os.fdopen(fd,"rb") as f:
        x=os.fstat(f.fileno())
        need(stat.S_ISREG(x.st_mode) and x.st_uid==0 and x.st_nlink==1 and stat.S_IMODE(x.st_mode)==0o600
             and 0<x.st_size<=4096,"recovery-record-unprotected")
        return json.loads(f.read(4097))
def sync(p):
    fd=os.open(p,FILE|os.O_DIRECTORY)
    try:os.fsync(fd)
    finally:os.close(fd)
def write(p,d):
    fd=os.open(p,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600)
    with os.fdopen(fd,"w") as f:json.dump(d,f,sort_keys=True);f.flush();os.fsync(f.fileno())
    sync(p.parent)

class Durable:
    def __init__(self):
        self.guard=Path(GUARD)
        self.root=Path(FIRST)
        trusted_dir(self.guard);trusted_dir(self.root)
        self.native=Journal(FIRST)
        self.pending=self.guard/"recovery-pending"
        self.archive=self.root/(PREFIX+".original-marker.json")
    def marker(self):return doc(self.pending)
    def attempt(self):return self.native.get(TX,"attempt")
    def outcome(self):return self.native.get(TX,"outcome")
    def claim(self):return doc(self.root/(PREFIX+".claim.json"))
    def write_claim(self,d):write(self.root/(PREFIX+".claim.json"),d)
    def finish(self,request,source):
        need(not os.path.lexists(self.archive) and
             self.marker()=={"transaction":TX,"requestSha256":request,"state":"first-origin-recovery-pending"},
             "recovery-marker-archive-conflict")
        write(self.root/(PREFIX+".original-healthy.json"),{"requestSha256":request,"sourceContainer":source,
                 "state":"original-healthy","announcer":"suspended"})
        self.native.write(TX,"outcome",{"state":"rolled-back","requestSha256":request})
        # Retain the original marker byte-for-byte alongside the journal.
        os.rename(self.pending,self.archive)
        sync(self.guard);sync(self.root)
        need(self.marker() is None and doc(self.archive)==
             {"transaction":TX,"requestSha256":request,"state":"first-origin-recovery-pending"},
             "recovery-marker-archive-not-confirmed")

class Fence:
    def __init__(self):
        self.path=Path(DATA)/"validated-release"
        self.d=os.open(self.path,FILE|os.O_DIRECTORY)
        self.f=os.open("control.json",FILE,dir_fd=self.d)
        self.pinned=identity(self.f)
        self.check()
    def check(self):
        v,_=read_control(self.d,1000)
        cur=os.stat("control.json",dir_fd=self.d,follow_symlinks=False)
        need(identity(self.d)==(self.path.stat().st_dev,self.path.stat().st_ino) and
             self.pinned==(cur.st_dev,cur.st_ino) and flags(self.f)&IMMUTABLE and flags(self.d)&IMMUTABLE
             and v["state"]=="suspended","recovery-announcer-fence-drift")
        no_inflight(self.d)
    def close(self):
        os.close(self.f);os.close(self.d)

def main():
    need(sys.argv[1:]==["--restore-original-0605bf23"],"recovery-exact-verb-required")
    journal=Durable()
    with exclusive_existing_lock(Path(GUARD)/"announcer-resume.lock",owner=0) as held:
        fence=Fence()
        try:return restore(docker=Docker(),journal=journal,fence=fence,held=held,hold=official_hold)
        finally:fence.close()

if __name__=="__main__":
    try:print(json.dumps(main(),sort_keys=True))
    except (ValueError,OSError,KeyError,TypeError) as e:
        print(json.dumps({"state":"blocked","reason":str(e),"automaticRetry":False}),file=sys.stderr)
        sys.exit(2)
