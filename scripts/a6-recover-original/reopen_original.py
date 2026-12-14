"""Close the recovered incident and invoke only the original Node announcer's resume."""
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys

CTL_HASH="886181fd5b6dc4633384120bdc2999cbf02d5ec02cbfde02b0d98f0431f8306f"
BOOT_HASH=""   # exact original OCI boot code remains enrolled by Docker config ID
ROOT=Path("/usr/local/lib/odisseu-a6/current")
EXPECTED="2a6c31b86a7040b75688fa02b757180e17cca526057981ed44b2ac824e1b61ae"
TOOL=Path("/var/lib/odisseu-a6/first-origin-recovery-0605bf23")
CONTROL="/app/data/validated-release/control.json"
def need(ok,code):
    if not ok:raise ValueError(code)

def no_matching_intent(intent,running):
    def version(value):
        need(isinstance(value,str) and value,"reopen-intent-version-uncertain")
        return value.removeprefix("v")
    if "intents" in intent:
        d=intent["intents"]
        need(type(d) is list and bool(d),"reopen-intent-shape-untrusted")
    elif intent.get("mode")=="resolve-active-groups-v1":
        d=[intent.get("confirmation")]
    else:d=[intent]
    for a in d:
        need(type(a) is dict,"reopen-intent-shape-untrusted")
        if a.get("status")=="confirmed" and a.get("rollbackComplete") is True:
            need(type(a.get("release")) is dict,"reopen-intent-shape-untrusted")
            need(version(a["release"].get("version"))!=version(running),"reopen-publishable-intent-present")

def file_read(p,limit,allow_missing=False):
    try:fd=os.open(p,os.O_RDONLY|os.O_CLOEXEC|os.O_NOFOLLOW|os.O_NONBLOCK)
    except FileNotFoundError:
        if allow_missing:return None
        raise
    with os.fdopen(fd,"rb") as f:
        a=os.fstat(fd)
        need(stat.S_ISREG(a.st_mode) and a.st_nlink==1 and 0<a.st_size<=limit,"reopen-input-untrusted")
        d=f.read(limit+1);b=os.fstat(fd)
        need(len(d)==a.st_size and (a.st_size,a.st_mtime_ns,a.st_ctime_ns)==(b.st_size,b.st_mtime_ns,b.st_ctime_ns),
             "reopen-input-drift")
        return d

def preflight(docker):
    import recover_original as r
    d=docker.inspect(r.LIVE)
    s=r.exact(d,r.LIVE,r.SOURCE,r.ORIGIN)
    need(s["Running"] and s["Pid"]>1 and s["Health"]["Status"]=="healthy","reopen-original-unhealthy")
    docker.jvm_ok()
    need(r.is_never_started(docker.inspect(r.ROLL_NAME)),"reopen-corrected-rollback-not-inert")
    cfg={}
    for line in d["Config"]["Env"]:
        k,_,v=line.partition("=")
        if k in ("RELEASE_ANNOUNCEMENT_INTENT_PATH","RELEASE_ANNOUNCEMENT_CONTROL_PATH"):
            need(k not in cfg,"reopen-ambiguous-config")
            cfg[k]=v
    need(cfg.get("RELEASE_ANNOUNCEMENT_CONTROL_PATH")==CONTROL,"reopen-control-path-drift")
    base=Path("/proc")/str(s["Pid"])/"root"
    js=base/"app/scripts/lib/release-announcer-control.cjs"
    need(hashlib.sha256(file_read(js,32768)).hexdigest()==CTL_HASH,"reopen-official-control-code-drift")
    version=json.loads(file_read(base/"app/package.json",262144))["version"]
    need(version.removeprefix("v")=="0.23.0","reopen-running-version-drift")
    intent=cfg.get("RELEASE_ANNOUNCEMENT_INTENT_PATH","")
    digest=None
    if intent.strip():
        need(intent.startswith("/app/data/") and not {"..","."}&set(Path(intent).parts),"reopen-intent-path-untrusted")
        raw=file_read(base/intent.lstrip("/"),512000,allow_missing=True)
        if raw:
            no_matching_intent(json.loads(raw),version)
            digest=hashlib.sha256(raw).hexdigest()
    return s["Pid"],s["StartedAt"],digest

def main():
    need(os.geteuid()==0 and ROOT.resolve(strict=True).name==EXPECTED and
         Path(__file__).resolve(strict=True).parent==TOOL and
         sys.argv[1:]==["--resume-after-restore-0605bf23"],"reopen-not-enrolled-entry")
    for p in (TOOL,ROOT.resolve()/"guarded",Path("/var/lib/odisseu-a6/installer/tools")):
        for d in (p,*p.parents):
            x=d.lstat()
            need(stat.S_ISDIR(x.st_mode) and x.st_uid==0 and not x.st_mode&0o022,"reopen-module-path-untrusted")
    sys.dont_write_bytecode=True
    sys.path[:0]=[str(TOOL),str(ROOT.resolve()/"guarded"),str(ROOT.resolve()),"/var/lib/odisseu-a6/installer/tools"]
    import recovery_host as h
    import recover_original as r
    from gce_identity import verify
    from socket import gethostname
    from official_observations import official_hold
    from linux_fence_flags import flags,IMMUTABLE
    from release_control_guard import no_inflight,read_control,exclusive_existing_lock
    verify(gethostname())
    journal=h.Durable()
    with exclusive_existing_lock(Path(r.GUARD)/"announcer-resume.lock",owner=0) as held:
        need(held() and official_hold(),"reopen-lock-or-hold-off")
        request=journal.attempt()["requestSha256"]
        need(request==r.REQUEST,"reopen-request-divergent")
        need(journal.outcome()=={"state":"rolled-back","requestSha256":request}
             and h.doc(journal.archive)=={"transaction":r.TX,"state":"first-origin-recovery-pending","requestSha256":request}
             and journal.marker() is None and not journal.native.unresolved(),"reopen-recovery-not-cleared")
        record=h.doc(journal.root/(r.PREFIX+".original-healthy.json"))
        need(record=={"requestSha256":request,"sourceContainer":r.SOURCE,"state":"original-healthy",
                      "announcer":"suspended"},"reopen-original-health-evidence-missing")
        docker=h.Docker()
        prior=preflight(docker)
        intent=journal.root/(r.PREFIX+".reopen-intent.json")
        done=journal.root/(r.PREFIX+".reopen-completed.json")
        need(not os.path.lexists(intent) and not os.path.lexists(done),"reopen-already-attempted-consult-only")
        fence=h.Fence()
        try:
            # Confirm no release attempt appeared inside the suspended window,
            # without printing message content or group identifiers.
            stopped=r.exact(docker.inspect(r.FAILED),r.FAILED,r.READER,r.SCOPE)
            need(stopped["Status"]=="exited" and stopped["Pid"]==0 and not stopped["Running"],
                 "reopen-failed-reader-not-stopped")
            docker.legacy_reader_untouched()
            for cid in (r.SOURCE,r.READER):
                logs=subprocess.run(["/usr/bin/docker","logs","--since","2026-12-14T09:51:48Z",cid],
                                    capture_output=True,timeout=12,check=False)
                need(logs.returncode==0 and len(logs.stdout)+len(logs.stderr)<=4000000,
                     "reopen-publication-observation-unavailable")
                need(b"release_announcement_attempt" not in logs.stdout+logs.stderr,
                     "reopen-publication-attempt-observed")
            need(preflight(docker)==prior and held() and official_hold(),"reopen-preflight-drift")
            fence.check()
            h.write(intent,{"requestSha256":request,"state":"starting-official-resume","sourceContainer":r.SOURCE})
            dflag,f_flag=flags(fence.d),flags(fence.f)
            try:
                flags(fence.f,f_flag&~IMMUTABLE)
                flags(fence.d,dflag&~IMMUTABLE)
                os.fsync(fence.d)
                p=subprocess.run(["/usr/bin/docker","exec","--user","1000:1000",r.SOURCE,"/usr/local/bin/node",
                                  "/app/scripts/lib/release-announcer-control.cjs","resume",CONTROL,
                                  "preserved-original-restored"],
                                 capture_output=True,timeout=10,check=False)
                need(p.returncode==0 and json.loads(p.stdout)["state"]=="open","reopen-official-resume-indeterminate")
                value,_=read_control(fence.d,1000);no_inflight(fence.d)
                need(value["state"]=="open" and official_hold() and preflight(docker)==prior,"reopen-postcheck-indeterminate")
                h.write(done,{"requestSha256":request,"state":"open","releasePublicationAttemptsDuringSuspension":0})
            except Exception:
                # Restore the fence only when the same suspended inode is still in place.
                now=os.stat("control.json",dir_fd=fence.d,follow_symlinks=False)
                if (now.st_dev,now.st_ino)==fence.pinned and read_control(fence.d,1000)[0]["state"]=="suspended":
                    flags(fence.f,f_flag);flags(fence.d,dflag);os.fsync(fence.d)
                raise
        finally:fence.close()
        print(json.dumps({"state":"original-healthy","announcer":"open","hold":True,
                          "releasePublicationAttemptsDuringSuspension":0},sort_keys=True))

if __name__=="__main__":
    try:main()
    except (ValueError,OSError,KeyError,TypeError) as e:
        print(json.dumps({"state":"blocked","reason":str(e),"automaticRetry":False}),file=sys.stderr)
        sys.exit(2)
