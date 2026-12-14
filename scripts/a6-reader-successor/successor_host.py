"""Official-host candidate for a stopped-only successor; retains all incumbent records."""
import json,shutil,os,re,socket,stat,subprocess,hashlib,secrets,sys,time
from pathlib import Path
HERE=Path(__file__).resolve().parent
CURRENT=Path("/usr/local/lib/odisseu-a6/current")
sys.path[:0]=[str(HERE),str(CURRENT/"guarded"),str(CURRENT)]
from successor_boundary import *
from successor_import import _stage_only,verified_layout,CTR
from successor_spec import staging_spec
from first_origin_scope_stage import (verify_key,verify_cold_backup,scope_environment,official_origin,official_lock,
                                      WINDOW,JVM,APPROVED_TEXT)
from first_origin_probe import _fingerprint,_rollback,_snapshot,DATA_SOURCE
from first_origin_runtime_factory import verify_jvm_base
from official_observations import official_hold
from first_origin_admission import canonical
from release_control_guard import exclusive_existing_lock

BASE=Path("/var/lib/odisseu-a6/successor-staging")
INPUT=BASE/"scope-reader-successor.oci.tar"
EVIDENCE=BASE/"stopped-successor-v3.json"
ROLES={"scope-reader":INPUT,"host":Path("/var/lib/odisseu-a6/artifacts/host-native-source.tar")}
for r in ("candidate","active-replacement","rollback-variant"):ROLES[r]=Path("/var/lib/odisseu-a6/artifacts")/(r+".oci.tar")
PREVIEW="9b5dce2f39d36f95b76b0a076919f03a94644318c59301c56dc6c93f7cc157aa"
CATALOG=HERE/"ROLE-BINDINGS.json"
PINNED_CID={SOURCE:"a75c632d0b86f47d04c0ad99140d0f54ec8f94b0ed81c3d01004ded6f999c79f",
 OLD:"9024beb2a36c014fde9e2085ccc118278935a9f2e50ddf7a915dc7b8079b7027",
 PREVIOUS:"070989d093f287fb77496921f68b8947d7a7a43ee6266fe94771881f380211fc",
 ROLLBACK:"576bb644834c4a0c7b7dac2bd913ac23b8bc373f022782ce1fbfd2f93e194acb"}

def safe_file(p,size=None):
 for v in p.parents:
  s=v.lstat()
  need(stat.S_ISDIR(s.st_mode) and s.st_uid==0 and not s.st_mode&0o022,"successor-parent-unprotected")
 f=os.fdopen(os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK),"rb")
 s=os.fstat(f.fileno())
 if not (stat.S_ISREG(s.st_mode) and s.st_nlink==1 and s.st_uid==0 and not s.st_mode&0o022
         and 0<s.st_size<=2**31 and (size is None or s.st_size<=size)):
  f.close();raise ValueError("successor-file-unprotected")
 return f

def run(*args):
 return subprocess.check_output(args,stdin=subprocess.DEVNULL,text=True,timeout=25,
             env={"PATH":"/usr/bin:/bin","LANG":"C"}).strip()

def read_checked(p,limit):
 with safe_file(p,limit) as f:return f.read()

def check_master():
 d=json.loads(read_checked(BASE/"master-observed-v3.json",4096))
 need(set(d)=={"revision","observedAt","generation","rolesSha256","ciRun"} and
      d["revision"]==RELEASE and d["generation"]==GEN and type(d["observedAt"]) is int and
      0<=int(time.time())-d["observedAt"]<=900 and d["ciRun"]==49264804899 and
      d["rolesSha256"]==hashlib.sha256(read_checked(CATALOG,32768)).hexdigest(),
      "successor-fresh-master-or-role-observation-missing")

def baseline(api):
 need(CURRENT.resolve(strict=True).name==GEN,"successor-generation-divergent")
 need(official_hold() is True,"successor-hold-not-on")
 guard=Path(LOCKPATH)
 need(not os.path.lexists(guard/"recovery-pending"),"successor-recovery-pending")
 values=run("/usr/bin/systemctl","show","odisseu-a6-scope-opener.service","-p","ActiveState","-p","MainPID")
 need(set(values.splitlines())=={"ActiveState=inactive","MainPID=0"},"successor-opener-not-inert")
 sock=Path(RO["/run/odisseu-release-scope-reader"])
 sd=sock.lstat()
 need(sock.resolve(strict=True)==sock and stat.S_ISDIR(sd.st_mode) and (sd.st_uid,sd.st_gid,stat.S_IMODE(sd.st_mode))==(1000,1000,0o700) and not list(sock.iterdir()),"successor-stale-socket-session")
 verify_jvm_base(api)
 node=api.inspect(SOURCE)
 held={n:api.inspect(n) for n in KEEP}
 need(all(held[n]["Id"]==i for n,i in PINNED_CID.items()),"successor-incumbent-container-drift")
 for n,m,state in ((OLD,OLD_READER,"exited"),(PREVIOUS,MANIFEST,"exited"),(ROLLBACK,CORRECTED_ROLLBACK,"created")):
  r=held[n]
  need(r["State"]["Status"]==state and r["State"]["Pid"]==0 and not r["State"]["Running"]
       and r["ImageManifestDescriptor"]["digest"]==m,"successor-retained-stage-drift")
 observed=_snapshot(Path(DATA_SOURCE)/"validated-release")
 marker=tuple((n,r["Id"],r["Name"],r["Image"],r["State"]["Status"],r["State"]["Pid"],r["State"]["StartedAt"]) for n,r in held.items())
 return node,(_fingerprint(node),_rollback(held["odisseu-a6-node-previous"]),observed,marker,verify_key())

def tags():
 return {z[0]:z[2] for l in run(CTR,"--namespace","moby","images","list").splitlines() if len(z:=l.split())>=3}

def main():
 need(sys.argv[1:]==["--prepare-stopped-successor-v3"],"successor-only-preparation-allowed")
 need(os.geteuid()==0 and sys.platform=="linux" and socket.gethostname()=="odisseu-core","successor-wrong-host")
 api=Boundary()
 node,state=baseline(api)
 admit(CURRENT.resolve(strict=True).name,RELEASE,SLOT,MANIFEST,CONFIG,ARCHIVE,api.inspect(SLOT))
 need(not os.path.lexists(EVIDENCE) and TAG not in tags(),"successor-existing-evidence-or-tag")
 check_master()
 role_raw=read_checked(CATALOG,32768); profile=json.loads(role_raw)
 need(set(profile)==set(ROLES) and len({v["manifest"] for v in profile.values()})==5
      and profile["scope-reader"]=={"manifest":MANIFEST,"archiveSha256":ARCHIVE}
      and profile["rollback-variant"]["manifest"]==CORRECTED_ROLLBACK,"successor-official-catalog-divergent")
 need(hashlib.sha256(read_checked(BASE/"announcement-approved.txt",32768)).hexdigest()==APPROVED_TEXT,
      "successor-approval-text-divergent")
 for k,p in ROLES.items():
  with safe_file(p) as f:need(hashlib.file_digest(f,"sha256").hexdigest()==profile[k]["archiveSha256"],
                                "successor-archive-digest-"+k)
 with safe_file(INPUT) as stream:
  need(verified_layout(stream,archive_sha=ARCHIVE,expected_manifest=MANIFEST,tag=TAG,out=Path("/dev/null"))==CONFIG,
       "successor-archive-config-divergent")
 origin,backup=verify_cold_backup()
 ctx=(WINDOW,origin,RELEASE,profile["candidate"]["manifest"],JVM,PREVIEW)
 scope=scope_environment(ctx)
 n,spec=staging_spec(observed=node,role="reader",binding={"manifest":MANIFEST,"config":CONFIG},scope=scope,scope_binding_verified=lambda:True)
 need(n==SLOT,"successor-build-slot-divergent")
 expected={(m["Target"]):((m["Source"] if m["Type"]=="bind" else "/var/lib/docker/volumes/"+m["Source"]+"/_data"),not m["ReadOnly"]) for m in spec["HostConfig"]["Mounts"]}
 spec["Image"]=TAG
 need(shutil.disk_usage(BASE).free>=10*2**30+2*463677440,"successor-import-capacity")
 tx=secrets.token_hex(32)
 created_file=None
 with official_lock() as hold_window,exclusive_existing_lock(Path(LOCKPATH)/"announcer-resume.lock",owner=0) as guard:
  def fresh():
   need(hold_window() and guard() and baseline(api)[1]==state and official_origin()==origin,"successor-baseline-changed")
   check_master()
   return True
  need(fresh() and api.inspect(SLOT) is None and TAG not in tags(),"successor-late-slot-collision")
  try:
   observed=_stage_only({"mode":"staging-only","startsAllowed":False,"roles":{"scope-reader":MANIFEST}},lambda _: (safe_file(INPUT),ARCHIVE),fresh,official_hold,BASE)
   need(observed["artifacts"]["scope-reader"]["config"]==CONFIG and fresh(),"successor-oci-import-result-divergent")
   cid=api.create(spec,tx)
   a=verify_created(api.inspect(SLOT),cid,tx,expected,DEFINITION["network"])
   need(verify_created(api.inspect(SLOT),cid,tx,expected,DEFINITION["network"])==a and fresh(),"successor-readback-divergent")
   a.update(rolesSha256=hashlib.sha256(role_raw).hexdigest(),backupManifestSha256=backup,
            releaseSha=RELEASE,mountsReadOnly=list(RO),scopeContext={"window":WINDOW,"origin":origin,"jvmDigest":JVM,"preview":PREVIEW})
   fd=os.open(EVIDENCE,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW|os.O_CLOEXEC,0o600)
   created_file=os.fstat(fd).st_ino
   with os.fdopen(fd,"wb") as f:f.write(canonical(a)+b"\n");f.flush();os.fsync(f.fileno())
   fd=os.open(BASE,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
   try:os.fsync(fd)
   finally:os.close(fd)
   print(json.dumps(a,sort_keys=True))
  except Exception:
   api.cleanup()
   if created_file is not None:
    need(EVIDENCE.lstat().st_ino==created_file,"successor-cleanup-evidence-drift")
    EVIDENCE.unlink()
   present=tags()
   if TAG in present:
    need(present[TAG]==MANIFEST,"successor-cleanup-image-drift")
    run(CTR,"--namespace","moby","images","rm",TAG)
   raise
if __name__=="__main__":main()
