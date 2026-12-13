import fcntl,json,os,re,shutil,subprocess,sys
from pathlib import Path
P=Path
ref=sys.argv[1];top=P(ref+"-image").resolve();root=(top/"root").resolve(strict=True)
idx=json.loads((top/"oci/index.json").read_bytes())
manifest=idx["manifests"][0]["digest"]
node="/usr/local/bin/node"
controlbin="/app/scripts/lib/release-announcer-control.cjs"
ingress="/app/scripts/lib/release-intent-ingress.cjs"
app_version=json.loads((root/"app/package.json").read_bytes())["version"]
data=root/"app/data"; data.mkdir(exist_ok=True)
os.chown(data,1000,1000)
assert not data.is_symlink()
if (data/"fixture-probe.cjs").is_file():
    assert {f.name for f in data.iterdir()}=={"fixture-probe.cjs","validated-release"}
    assert not any((data/"validated-release").iterdir())
    (data/"fixture-probe.cjs").unlink();(data/"validated-release").rmdir()
assert not any(data.iterdir())
cdir=data/"validated-release"; cdir.mkdir(mode=0o700); os.chown(cdir,1000,1000)
control=cdir/"control.json"; lease=cdir/"control.json.publication-inflight"
queue=data/"fixture-queue.log"; sends=data/"fixture-send.log"
runtime_guard=root/"run/odisseu-announcer-guard"
guard=Path(os.environ["A6_CI_HOST_GUARD"]).resolve(strict=True)
assert runtime_guard.is_dir()
def inode(p):
    x=p.stat()
    return [x.st_dev,x.st_ino]
assert inode(guard)==inode(runtime_guard)
lock=guard/"announcer-resume.lock"; lock.touch(mode=0o644)
pending=guard/"recovery-pending"; ready=guard/"ready"; ready.touch(mode=0o644)
assert inode(lock)==inode(runtime_guard/lock.name)
print(json.dumps({"hostGuard":str(guard),"nodeGuard":"/run/odisseu-announcer-guard","lockInode":inode(lock)}),flush=True)
src=data/"fixture-probe.cjs"
src.write_text("""
const fs=require('fs'), cp=require('child_process');
const source=process.argv[2];
const control='/app/data/validated-release/control.json';
const root='/run/odisseu-announcer-guard';
const competing=()=>cp.spawnSync('/usr/bin/flock',['-x','-n','-E','74',root+'/announcer-resume.lock','/bin/true']).status;
async function main() {
 if (source==='publisher') {
   const M=require('node:module'), prev=M._load;
   M._load=function(name,owner,...args) {
     if(name==='./release-announcement-receipt.cjs'&&owner.filename==='/app/scripts/lib/release-intent-ingress.cjs') {
       return {makePublisher:()=>async()=> {
         if(competing()!==74) throw Error('fixture_enqueue_guard_not_held');
         fs.appendFileSync('/app/data/fixture-queue.log','fixture:queued\\n');
         return {status:'announcement-queued'};
       }};
     }
     return prev.call(this,name,owner,...args);
   };
   const data=JSON.parse(fs.readFileSync(0,'utf8'));
   return require('/app/scripts/lib/release-intent-ingress.cjs').acceptApprovedReceipt(data);
 }
 const ctl=require('/app/scripts/lib/release-announcer-control.cjs').makeControl(control);
 return ctl.withPublication(async ({assertOpen})=>{
   if(competing()!==74) throw Error('fixture_send_guard_not_held');
   assertOpen();
   fs.appendFileSync('/app/data/fixture-send.log','fixture:send\\n');
   return {status:'fixture-send'};
 });
}
main().then(x=>console.log(JSON.stringify(x))).catch(e=>{
 console.error(JSON.stringify({code:e.code||e.message})); process.exitCode=1;
});
""")
sandbox = """
import os,sys,ctypes
with open("/proc/net/dev",encoding="ascii") as f:
    devices=[x.split(":")[0].strip() for x in f if ":" in x]
assert devices==["lo"],devices
assert ctypes.CDLL(None,use_errno=True).prctl(38,1,0,0,0)==0
os.chroot(sys.argv[1]);os.chdir("/")
os.setgroups([]);os.setgid(1000);os.setuid(1000)
assert os.getuid()==1000 and os.getgid()==1000
os.execv(sys.argv[2],sys.argv[2:])
"""
def run(args,extra=None,body=None):
    opts=["/usr/bin/unshare","--net","--",sys.executable,"-I","-c",sandbox,str(root)]
    return subprocess.run(opts+[node,*args],env={"PATH":"/usr/local/bin:/usr/bin:/bin",**(extra or {})},
                  input=body,text=True,capture_output=True,timeout=12)
p=run(["--version"])
assert p.returncode==0 and re.fullmatch(r"v[0-9.]+",p.stdout.strip()),p.stderr
print(ref,manifest,"Node",p.stdout.strip(),"app",app_version,"network=loopback-only",flush=True)
env=dict(RELEASE_ANNOUNCER_ENABLED="true",RELEASE_ANNOUNCEMENT_GROUP_BATCH="true",
    RELEASE_ANNOUNCEMENT_WINDOW_ID="lab-guard-01",RELEASE_ANNOUNCEMENT_IMAGE_SHA="a"*40,
    RELEASE_ANNOUNCEMENT_CONTROL_PATH="/app/data/validated-release/control.json",
    RELEASE_ANNOUNCEMENT_INTENT_PATH="/app/data/validated-release/lab-guard-01.intent.json")
body=json.dumps(dict(plan=dict(windowId=env["RELEASE_ANNOUNCEMENT_WINDOW_ID"],imageSha=env["RELEASE_ANNOUNCEMENT_IMAGE_SHA"]),
                     announcement=dict(release=dict(version=app_version))))
def reset(state):
    for x in (control,lease,queue,sends,pending): x.unlink(missing_ok=True)
    ready.touch(mode=0o644)
    if state!="absent":
        control.write_text(json.dumps(dict(version=1,state=state,updatedAt="fixture",reason="lab")))
        control.chmod(0o600); os.chown(control,1000,1000)
def result_state():
    return json.loads(control.read_bytes())["state"] if control.exists() else "absent"
blocked_profiles=[
 ("resume","suspended"),("initialize-open","absent"),("publisher","absent"),
 ("publisher","suspended"),("publisher","open"),("whatsapp-bootstrap-publication","open")
]
cases=[]
for condition in ("activation-lock","rollback-lock","recovery-pending","guard-not-ready"):
    cases.extend((condition,route,state,"blocked") for route,state in blocked_profiles)
# Ordinary controls still work when the guard is available; no silent deny-all.
cases += [("clear",r,s,out) for r,s,out in (
 ("resume","suspended","opened"),("initialize-open","absent","opened"),
 ("publisher","absent","blocked"),("publisher","suspended","blocked"),("publisher","open","queued"),
 ("whatsapp-bootstrap-publication","open","fixture-send"),("whatsapp-bootstrap-publication","suspended","blocked")
)]
cases.append(("publication-inflight","publisher","open","blocked"))
for condition,route,before,expected in cases:
    reset(before)
    before_bytes=control.read_bytes() if control.exists() else None
    with lock.open("rb") as sibling:
        if condition.endswith("-lock"):
            fcntl.flock(sibling,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with lock.open("rb") as other:
                try: fcntl.flock(other,fcntl.LOCK_EX|fcntl.LOCK_NB)
                except BlockingIOError: pass
                else: raise RuntimeError("fixture not exclusive")
        elif condition=="recovery-pending": pending.touch(mode=0o600)
        elif condition=="guard-not-ready": ready.unlink()
        elif condition=="publication-inflight": lease.touch(mode=0o600); os.chown(lease,1000,1000)
        if route in ("resume","initialize-open"):
            out=run([controlbin,route,env["RELEASE_ANNOUNCEMENT_CONTROL_PATH"]])
        else:
            out=run(["/app/data/fixture-probe.cjs",route],env,body if route=="publisher" else None)
    status={}
    for raw in (out.stdout,out.stderr):
        try:
            x=json.loads(raw)
            if isinstance(x,dict): status.update({k:v for k,v in x.items() if k in ("status","code","state")})
        except ValueError: pass
    after=result_state(); after_bytes=control.read_bytes() if control.exists() else None
    q=queue.read_text().count("fixture:queued") if queue.is_file() else 0
    n=sends.read_text().count("fixture:send") if sends.is_file() else 0
    known_rejection=(status.get("code") in ("announcement_maintenance_active","announcement_recovery_pending","publication_suspended","ENOENT")
      or status.get("status") in ("announcement-suspended","announcement-maintenance-active","announcement-recovery-pending",
                                  "announcement-publication-inflight","announcement-control-unavailable"))
    ok={"blocked":before_bytes==after_bytes and q==0 and n==0 and known_rejection,
        "opened":after=="open" and q==0 and n==0 and out.returncode==0,
        "queued":after=="open" and q==1 and n==0 and out.returncode==0,
        "fixture-send":after=="open" and q==0 and n==1 and out.returncode==0}[expected]
    print(json.dumps(dict(ref=ref,route=route,condition=condition,before=before,after=after,queued=q,sends=n,
                          result=status,exit=out.returncode,pass_=ok),sort_keys=True),flush=True)
    assert ok, (condition,route,out.stdout,out.stderr)
reset("absent")

def after_uncertain():
    assert inode(pending)==inode(runtime_guard/pending.name)
    print(json.dumps({"durableMarkerInode":inode(pending),"markerFsynced":True}),flush=True)
    for cmd,start in (("initialize-open","absent"),("resume","suspended"),("publisher","open")):
        control.unlink(missing_ok=True)
        if start!="absent":
            control.write_text(json.dumps(dict(version=1,state=start,updatedAt="fixture",reason="lab")))
            control.chmod(0o600); os.chown(control,1000,1000)
        before=control.read_bytes() if control.exists() else None
        if cmd=="publisher":
            p=run(["/app/data/fixture-probe.cjs",cmd],env,body)
            assert json.loads(p.stdout)["status"]=="announcement-recovery-pending",p.stderr
        else:
            p=run([controlbin,cmd,env["RELEASE_ANNOUNCEMENT_CONTROL_PATH"]])
            assert json.loads(p.stderr)["code"]=="announcement_recovery_pending",p.stderr
        assert before==(control.read_bytes() if control.exists() else None)
        assert not queue.exists() and not sends.exists()
from recovery_probe import prove
print(json.dumps(dict(ref=ref,linkedHostReplay=prove(lock,pending,after_uncertain)),sort_keys=True),flush=True)
reset("absent")
