"""Official, permission-only entry generation update; never edits old objects."""
import os, io, json, hashlib, re, stat, tarfile, subprocess, sys, tempfile
from pathlib import Path, PurePosixPath
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0,str(_Path(__file__).resolve(strict=True).parent))

OPS=("active-ready-install","active-ready-supervise")
OVER=set()
TOP_OVER={"a6_root_backup.py","a6_container_residues.py","a6_retained_rollback.py",
          "a6_rollback_replacement.py","a6_snapshot_archive_link.py","a6_snapshot_backup.py",
          "a6_fresh_snapshot_emission.py","a6_snapshot_audit_coordinator.py"}
PACK={"permissions_host.py","catalog_post_activation.py","sealed-baseline.json","launcher",
      "odisseu-a6-snapshot-review.service","odisseu-a6-scope-opener.service"}|TOP_OVER
UID=1000
ACL="u::rwx,u:1000:--x,g::---,m::--x,o::---"
ACLV=["user::rwx","user:1000:--x","group::---","mask::--x","other::---"]
PRIVATE=Path("/var/lib/odisseu-a6/snapshot-review-v1")
UNIT="odisseu-a6-snapshot-review.service"
def req(ok,message):
    if not ok:raise ValueError(message)
def sha(raw):return hashlib.sha256(raw).hexdigest()
def enc(obj):return (json.dumps(obj,sort_keys=True,separators=(",",":"))+"\n").encode()
def fsync(p):
    fd=os.open(p,os.O_DIRECTORY|os.O_NOFOLLOW|os.O_RDONLY)
    try:os.fsync(fd)
    finally:os.close(fd)
def get(p, mode=None):
    fd=os.open(p,os.O_NOFOLLOW|os.O_NONBLOCK|os.O_RDONLY)
    with os.fdopen(fd,"rb") as f:
        a=os.fstat(f.fileno())
        req(stat.S_ISREG(a.st_mode) and a.st_uid==a.st_gid==0 and a.st_nlink==1 and
             (mode is None or stat.S_IMODE(a.st_mode)==mode) and 0<a.st_size<=4*1024*1024,"perm-untrusted-file")
        raw=f.read(a.st_size+1); b=p.lstat()
        req(len(raw)==a.st_size and (a.st_dev,a.st_ino,a.st_ctime_ns)==(b.st_dev,b.st_ino,b.st_ctime_ns),"perm-file-drift")
        return raw
def put(p,data,mode):
    fd,name=tempfile.mkstemp(dir=p.parent,prefix=".perm-")
    try:
        with os.fdopen(fd,"wb") as f:
            os.fchmod(f.fileno(),mode)
            f.write(data);f.flush();os.fsync(f.fileno())
        os.replace(name,p);fsync(p.parent)
    finally:
        if os.path.lexists(name):os.unlink(name)
def safe(n):
    x=PurePosixPath(n)
    return bool(x.parts) and x.as_posix()==n and not x.is_absolute() and all(
        i not in (".","..") and re.fullmatch(r"[a-zA-Z0-9_.-]+",i) for i in x.parts)
def seal(raw,expected):
    req(set(expected)=={"archive","manifest"} and sha(raw)==expected["archive"],"perm-package-digest")
    with tarfile.open(fileobj=io.BytesIO(raw),mode="r:") as t:
        ms=t.getmembers()
        req(len(ms)==len(PACK)+1 and all(m.isfile() and m.size>0 for m in ms) and
             {m.name for m in ms}==PACK|{"MANIFEST.json"},"perm-package-members")
        files={m.name:t.extractfile(m).read() for m in ms}
    m=files.pop("MANIFEST.json")
    req(sha(m)==expected["manifest"] and json.loads(m)=={"kind":"a6-snapshot-review-v1","uid":UID,
        "directoryAcl":ACL,"executorAcl":{"top":executor_acl(True),"guarded":executor_acl(False)},"files":{k:sha(v) for k,v in files.items()}}, "perm-manifest-drift")
    return m,files
def call(args):
    return subprocess.run(args,text=True,capture_output=True,check=True,timeout=10)
def mode(p,wanted):
    s=p.lstat()
    req(stat.S_ISDIR(s.st_mode) and (s.st_uid,s.st_gid)==(0,0) and
         stat.S_IMODE(s.st_mode)==wanted,"perm-directory-mode-or-owner")
def executor_acl(root):
    return ("u::rwx,u:1000:--x,u:1002:r-x,g::---,m::r-x,o::---" if root else
            "u::rwx,u:1000:--x,u:1002:--x,g::---,m::--x,o::---")
def check_executor_acl(p,root):
    mode(p,0o750 if root else 0o710)
    expected=executor_acl(root).replace("u:","user:").replace("g:","group:").replace("m:","mask:").replace("o:","other:").split(",")
    actual=call(["/usr/bin/getfacl","-cpn","--",str(p)]).stdout.splitlines()
    req([v for v in actual if v]==expected,"canonical-release-executor-acl-divergent")
def set_executor_acl(p,root):
    mode(p,0o700)
    call(["/usr/bin/setfacl","--set="+executor_acl(root),"--",str(p)])
    check_executor_acl(p,root);fsync(p)

def set_acl(p):
    mode(p,0o700)
    call(["/usr/bin/setfacl","--set="+ACL,"--",str(p)])
    check_acl(p);fsync(p)
def check_acl(p):
    mode(p,0o710)
    acl=call(["/usr/bin/getfacl","-cpn","--",str(p)]).stdout.splitlines()
    req([v for v in acl if v]==ACLV,"perm-directory-acl-drift")

class PathSet:
    def __init__(self,root=Path("/")):
        self.top=root/"usr/local/lib/odisseu-a6"
        self.rel=self.top/"releases"
        self.current=self.top/"current"
        self.unit=root/"etc/systemd/system"/UNIT
        self.opener=root/"etc/systemd/system/odisseu-a6-scope-opener.service"
        self.launcher=root/"usr/local/libexec/odisseu-a6/a6-root-backup"
        self.opener_receipt=root/"var/lib/odisseu-a6/entry-update-v1/opener-rearm-receipt.json"
        self.intent=root/"var/lib/odisseu-a6/entry-update-v1/opener-rearm-intent.json"
        self.state=root/PRIVATE.relative_to("/")

class Install:
    def __init__(self,paths,raw,pins,stable):
        self.p,self.stable=paths,stable
        self.man,self.files=seal(raw,pins)
        self.baseline=json.loads(self.files["sealed-baseline.json"])
        b=self.baseline
        req(set(b)=={"old","oldFiles","oldDirs","oldRoot","unitSha","intentSha","catalogBefore","launcherSha","openerReceiptSha","protected","registrySourceSha","policySha","imageVerifierSourceSha"} and
             re.fullmatch(r"[0-9a-f]{64}",b["old"]) and set(b["oldDirs"])=={"guarded"} and
             b["oldRoot"]==0o750 and b["oldDirs"]["guarded"]==0o710 and
             all(safe(n) and set(v)=={"sha","mode"} and v["mode"] in (0o600,0o644) for n,v in b["oldFiles"].items()),
             "perm-baseline-shape")
        self.old=paths.rel/b["old"]
        self.new=paths.rel/pins["manifest"]
        self.previous="releases/"+self.old.name
        self.next="releases/"+self.new.name
        self.tx=paths.state/"transaction.json"
        self.saved_launcher=paths.state/"launcher-before"
        self.saved_unit=paths.state/"opener-before"
    def reload(self):
        if self.p.top==Path("/usr/local/lib/odisseu-a6"):
            call(["/usr/bin/systemctl","daemon-reload"])
    def base_verify(self):
        self.stable()
        b=self.baseline
        req((sha(get(self.p.opener,0o644))==b["unitSha"] or get(self.p.opener,0o644)==self.files[self.p.opener.name]) and sha(get(self.p.intent,0o600))==b["intentSha"],
            "perm-opener-unit-or-reserved-transaction-drift")
        check_executor_acl(self.old,True);check_executor_acl(self.old/"guarded",False)
        req(sha(get(self.p.opener_receipt,0o600))==b["openerReceiptSha"],"catalog-opener-receipt-drift")
        return self.verify_tree(self.old,False)
    def verify_tree(self,path,fresh):
        check_executor_acl(path,True);check_executor_acl(path/"guarded",False)
        items=self.baseline["oldFiles"]
        overlay=dict()
        if fresh:
            overlay={n:(self.files[n],0o644) for n in ({"guarded/"+x for x in OVER}|TOP_OVER)}
            req(set(overlay)==({"guarded/"+n for n in OVER}|TOP_OVER),"catalog-overlay-members")
            oldmanifest=json.loads(get(self.old/"guarded-kit-manifest.json",0o644))
            oldmanifest["files"].update({n:sha(raw) for n,(raw,_) in overlay.items()})
            overlay["guarded-kit-manifest.json"]=(enc(oldmanifest),0o644)
            overlay["snapshot-review-kit-manifest.json"]=(self.man,0o600)
        expected=set(items)|set(overlay)
        actual={n.relative_to(path).as_posix() for n in path.rglob("*") if n.is_symlink() or not n.is_dir()}
        actual={n for n in actual if "__pycache__" not in PurePosixPath(n).parts}
        req(actual==expected,"perm-tree-file-set-drift")
        out={}
        for n,x in items.items():
            if n in overlay:continue
            data=get(path/n,x["mode"])
            req(sha(data)==x["sha"],"perm-generation-content-drift")
            out[n]=data
        for n,(raw,mode) in overlay.items():
            req(get(path/n,mode)==raw,"catalog-installed-overlay-drift")
        return out
    def target(self):
        st=self.p.current.lstat()
        req(stat.S_ISLNK(st.st_mode) and st.st_uid==0,"perm-pointer-drift")
        return os.readlink(self.p.current)
    def switch(self,target):
        with tempfile.TemporaryDirectory(prefix=".perm-link-",dir=self.p.top) as tmp:
            x=Path(tmp)/"link"
            x.symlink_to(target)
            os.replace(x,self.p.current);fsync(self.p.top)
    def txval(self,state):
        return enc({"old":self.previous,"new":self.next,"state":state})
    def publish(self,checkpoint=lambda _:None):
        source=self.base_verify()
        req(self.target()==self.previous and not os.path.lexists(self.tx) and
             not os.path.lexists(self.new),"perm-before-write-drift")
        original_unit=get(self.p.opener,0o644)
        req(sha(original_unit)==self.baseline["unitSha"] and not os.path.lexists(self.saved_unit),
            "active-install-original-unit-drift")
        req(original_unit==self.files[self.p.opener.name],"active-completed-unit-must-not-change")
        put(self.saved_unit,original_unit,0o600)
        before=get(self.p.launcher,0o755)
        req(sha(before)==self.baseline["launcherSha"] and not os.path.lexists(self.saved_launcher),"catalog-launcher-before-drift")
        put(self.saved_launcher,before,0o600)
        put(self.tx,self.txval("prepared"),0o600)
        checkpoint("record")
        stage=Path(tempfile.mkdtemp(dir=self.p.rel,prefix=".permission-stage-"))
        (stage/"guarded").mkdir(mode=0o700);fsync(stage)
        for n in ({"guarded/"+x for x in OVER}|TOP_OVER):source[n]=self.files[n]
        oldmanifest=json.loads(source["guarded-kit-manifest.json"])
        oldmanifest["files"].update({n:sha(source[n]) for n in ({"guarded/"+x for x in OVER}|TOP_OVER)})
        source["guarded-kit-manifest.json"]=enc(oldmanifest)
        for n,data in source.items():put(stage/n,data,self.baseline["oldFiles"].get(n,{"mode":0o644})["mode"])
        put(stage/"snapshot-review-kit-manifest.json",self.man,0o600)
        set_executor_acl(stage/"guarded",False);set_executor_acl(stage,True)
        self.verify_tree(stage,True)
        req(not os.path.lexists(self.new),"perm-generation-destination-conflict")
        os.rename(stage,self.new);fsync(self.p.rel)
        checkpoint("generation")
        self.base_verify()
        req(self.target()==self.previous,"perm-before-switch-drift")
        self.switch(self.next);checkpoint("pointer")
        req(get(self.p.launcher,0o755)==before,"catalog-launcher-before-publish-drift")
        old=before.decode()
        new=self.files["launcher"].decode()
        marker='    if sys.argv[1:2]==["--guarded-reader-reconcile"]:\n'
        n0=new.index('    if sys.argv[1:2]==["--snapshot-status"]:\n')
        n1=new.index(marker,n0)
        req(new[:n0]+new[n1:]==old and '\n        raise SystemExit(cli())\n' in new[n0:n1],
            "catalog-snapshot-only-launcher-divergent")
        put(self.p.launcher,self.files["launcher"],0o755);checkpoint("launcher")
        req(get(self.p.opener,0o644)==original_unit,"active-install-unit-before-publish-drift")
        checkpoint("unit")
        checkpoint("daemon-reload")
        self.verify_tree(self.new,True)
        self.base_verify()
        req(self.target()==self.next,"perm-after-switch-drift")
        # The real unit's service UID can open exactly its script; never run it here.
        uid=["/usr/bin/setpriv","--reuid","1000","--regid","1000","--clear-groups","--"]
        call([*uid,"/usr/bin/test","-r",str(self.p.current/"guarded/scope_opener_service.py")])
        call([*uid,"/usr/bin/test","!","-r",str(self.p.current/"guarded/reconciliation-binding.json")])
        executor=["/usr/bin/setpriv","--reuid","1002","--regid","1003","--clear-groups","--"]
        call([*executor,"/usr/bin/test","-r",str(self.p.current/"a6_auto_deploy.py")])
        call([*executor,"/usr/bin/test","!","-r",str(self.p.current/"guarded/reconciliation-binding.json")])
        # The new pointer and launcher are live, but not yet accepted.
        # ExecStopPost restores either provisional state if review never completes.
        put(self.tx,self.txval("post-activation-review"),0o600)
        checkpoint("post-activation-review")

    def finish_activation(self, trusted_checks):
        """Accept only after the synchronous, installer-owned postchecks succeed."""
        self.base_verify()
        req(get(self.tx,0o600)==self.txval("post-activation-review"),
            "catalog-post-activation-review-unexpected-state")
        try:
            req(self.target()==self.next and get(self.p.launcher,0o755)==self.files["launcher"],
                "catalog-post-activation-entry-drift")
            self.verify_tree(self.new,True)
            verdict=trusted_checks()
            req(type(verdict) is dict and verdict=={
                "guard":True,"helper":True,"manifest":True
            } and all(type(v) is bool for v in verdict.values()),
                "catalog-post-activation-check-failed")
            self.base_verify()
            self.verify_tree(self.new,True)
            req(self.target()==self.next and get(self.p.launcher,0o755)==self.files["launcher"]
                and get(self.tx,0o600)==self.txval("post-activation-review"),
                "catalog-post-activation-final-drift")
            put(self.tx,self.txval("committed"),0o600)
        except (ValueError,OSError,subprocess.SubprocessError):
            self.supervise()
            raise
        return self.supervise()

    def supervise(self):
        self.base_verify()
        actual=self.target()
        launcher=get(self.p.launcher,0o755)
        unit=get(self.p.opener,0o644)
        if not os.path.lexists(self.tx):
            req(actual==self.previous and sha(launcher)==self.baseline["launcherSha"] and sha(unit)==self.baseline["unitSha"],"catalog-no-record-but-live-changed")
            return "previous-intact"
        r=get(self.tx,0o600)
        req(actual in (self.previous,self.next),"perm-unknown-generation-no-overwrite")
        before=get(self.saved_launcher,0o600)
        unit_before=get(self.saved_unit,0o600)
        req(sha(unit_before)==self.baseline["unitSha"] and unit==unit_before==self.files[self.p.opener.name],
            "active-install-opener-unit-divergent")
        req(sha(before)==self.baseline["launcherSha"] and launcher in (before,self.files["launcher"]),"catalog-launcher-divergent")
        if r==self.txval("previous-restored"):
            req(actual==self.previous and launcher==before and unit==unit_before,
                "catalog-restored-state-drift")
            return "previous-restored"
        if r==self.txval("committed"):
            self.verify_tree(self.new,True)
            req(actual==self.next and launcher==self.files["launcher"] and unit==self.files[self.p.opener.name],"catalog-committed-state-drift")
            return "committed-kept"
        req(r in (self.txval("prepared"),self.txval("post-activation-review")),
            "perm-transaction-divergent")
        # The candidate may be exactly what failed. Validate the previous
        # generation and owned entries, not the failed candidate, before restoring.
        self.base_verify()
        if launcher!=before:
            req(get(self.p.launcher,0o755)==launcher,"catalog-launcher-changed-before-restore")
            put(self.p.launcher,before,0o755)
        if unit!=unit_before:
            req(get(self.p.opener,0o644)==unit,"active-install-unit-changed-before-restore")
            put(self.p.opener,unit_before,0o644)
        if actual!=self.previous:self.switch(self.previous)
        req(self.target()==self.previous,"perm-rollback-readback")
        self.base_verify()
        req(get(self.p.launcher,0o755)==before and get(self.p.opener,0o644)==unit_before,
            "catalog-restored-entry-drift")
        put(self.tx,self.txval("previous-restored"),0o600)
        return "previous-restored"


def protected_scene(files, win, held):
    from reconciliation_entry_candidate import GUARD,JOURNAL,load_binding
    from official_observations import official_hold
    from parked_successor_entry import Backend,load_enrollment,REARM
    from successor_executor_resumable import read,names,optional
    from first_origin_runtime_factory import verify_jvm_base
    profile=Path("/etc/odisseu-a6/active-successor-enrolled-v1/profile.json")
    pins=json.loads(files["sealed-baseline.json"])["protected"]
    tx=pins["tx"]
    marker=GUARD/"recovery-pending"
    paths={"profile":profile,"attempt":names(JOURNAL,tx)[0]}
    for n in set(pins)-{"tx","profile","attempt","registry","approval","masterPair"}:paths[n]=JOURNAL/(tx+"."+n+".json")
    origin=Path("/usr/local/lib/odisseu-a6/releases/3f7191efe6f2f6c9deacf029c236e1fc73e44181e5e0689f05d13a6b8b410f3b")
    mm,p,c,roles=load_enrollment(origin)
    stamp=read(REARM)[1]
    prior=Backend(origin,stamp,p,c,roles,load_binding(),sha(mm))
    def stable():
        req(win() and held() and official_hold() is True,"active-recovery-installer-lock-or-hold")
        req({n:sha(get(p,0o600)) for n,p in paths.items()}=={k:v for k,v in pins.items() if k not in ("tx","registry","approval","masterPair")},
            "active-recovery-installer-protected-records-divergent")
        req(not os.path.lexists(marker) and sha(get(Path("/etc/odisseu-a6/official-operational-baseline-e9403a0.json"),0o600))==pins["registry"],
             "official-images-install-recovery-or-baseline-drift")
        req(sha(get(Path("/etc/odisseu-a6/official-master-release-pair-080d5f3.json"),0o600))==pins["masterPair"],
            "post_v3_probe_diag_master_pair_divergent")
        approval=Path("/etc/odisseu-web-deploy/release/panel-approved-announcement.json")
        fd=os.open(approval,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        with os.fdopen(fd,"rb") as f:
            st=os.fstat(f.fileno())
            req(st.st_uid==0 and st.st_nlink==1 and stat.S_ISREG(st.st_mode) and stat.S_IMODE(st.st_mode)==0o640 and
                sha(f.read(24001))==pins["approval"],"official-images-install-scope-approval-drift")
        c=read(JOURNAL/(tx+".completed-marker-closure.json"))[1]
        req(c["transaction"]==tx and c["observed"]["scopeCount"]==10 and c["observed"]["scopeReads"]==2 and
            c["markerSha256"]==pins["completed-pending-marker"],"active-baseline-install-closure-divergent")
        pack=json.loads(files["sealed-baseline.json"])
        req(sha(get(Path("/etc/odisseu-a6/automatic-plan.json"),0o600))==pack["policySha"] and
             sha(get(Path("/usr/local/lib/odisseu-a6/releases/da33f4ab0c56ef51463b71a26cb8874f4a590b6c67a435ed27da087a48c35d1b/a6_post_v3_plan.py"),0o644))==pack["registrySourceSha"],
             "active-baseline-executor-policy-divergent")
        import pwd
        account=pwd.getpwnam("caioclavico")
        req((account.pw_uid,account.pw_gid)==(1002,1003),"canonical-release-executor-account-divergent")
        prior.expected_guard()
        verify_jvm_base(prior.api)
        from scope_opener_client import observe
        from dataclasses import asdict
        req(asdict(observe())==read(JOURNAL/(tx+".active-opener-outcome.json"))[1]["next"],
            "active-completed-installer-opener-divergent")
        names_by_role=("odisseu-a6-scope-reader-prior-preserved","odisseu-a6-node","odisseu-a6-guarded-rollback-authenticated-v5")
        lines=call(["/usr/bin/docker","--host","unix:///run/docker.sock","inspect","--format",'{"Id":{{json .Id}},"State":{{json .State}}}',*names_by_role]).stdout.splitlines()
        rows=[json.loads(row) for row in lines]
        cfg=json.loads(get(profile,0o600))
        ids=(roles["reader"].id,cfg["reader"]["id"],roles["rollback"].id)
        from official_observations import OfficialRuntimeHealth
        req(len(rows)==3 and tuple(r["Id"] for r in rows)==ids and
            rows[0]["State"]["Pid"]==0 and rows[0]["State"]["ExitCode"]==0 and rows[2]["State"]["Pid"]==0 and
            [r["State"]["Status"] for r in rows]==["exited","running","created"] and
            OfficialRuntimeHealth.explicit_ready(rows[1]["State"]),
            "active-completed-installer-reader-state")
    return stable

def main():
    req(os.geteuid()==0 and sys.platform=="linux" and sys.argv[1:] in ([OPS[0]],[OPS[1]]),"perm-verb-refused")
    req(Path(__file__).resolve(strict=True).parent==PRIVATE,"perm-not-official-path")
    p=PathSet()
    pins=json.loads(get(p.state/"pins.json",0o600))
    raw=get(p.state/"kit.tar",0o600)
    ticket=get(p.state/"registration.json",0o600)
    stamp=json.loads(ticket)
    req(get(p.state/"registration-accepted",0o600)==sha(ticket).encode()+b"\n"
        and stamp["new"]=="releases/"+pins["manifest"] and stamp["archive"]==pins["archive"]
        and stamp["review"]==sha(get(p.state/"catalog-review.json",0o600))
        and stamp["activated"] is False,"catalog-registration-admission-invalid")
    _,files=seal(raw,pins)
    req(get(Path(__file__),0o600)==files["permissions_host.py"] and get(p.unit,0o644)==files[UNIT],
        "perm-supervisor-drift")
    old=p.rel/json.loads(files["sealed-baseline.json"])["old"]
    sys.path[:0]=[str(old/"guarded"),str(old)]
    from first_origin_scope_stage import official_lock
    from release_control_guard import exclusive_existing_lock
    from reconciliation_entry_candidate import load_binding,runtime,DockerReadAndRestrictedDriver,GUARD,JOURNAL
    from successor_executor_resumable import prior_closed
    from entry_binding import record_digests
    from a6_recovery_admission import require_recovery_clear
    from scope_opener_client import observe,HOST
    from dataclasses import asdict
    with official_lock() as win,exclusive_existing_lock(GUARD/"announcer-resume.lock",owner=0) as held:
        stable=protected_scene(files,win,held)
        i=Install(p,raw,pins,stable)
        if sys.argv[1]==OPS[0]:
            module=Path(__file__).resolve(strict=True).with_name("catalog_post_activation.py")
            req(get(module,0o600)==files["catalog_post_activation.py"],"catalog-review-engine-drift")
            # Import only the sealed root-owned neighbor; old generation paths
            # must not be able to shadow this verifier.
            import importlib.util
            spec=importlib.util.spec_from_file_location("a6_pinned_catalog_review",module)
            review=importlib.util.module_from_spec(spec)
            sys.modules["permissions_host"]=sys.modules[__name__]
            spec.loader.exec_module(review)
            verdict=review.activate(i)
            put(p.state/"receipt",(verdict+"\n").encode(),0o600)
        else:
            try:verdict=i.supervise()
            except (ValueError,OSError,subprocess.SubprocessError):
                put(p.state/"receipt",b"blocked-inspection-only\n",0o600);raise
            put(p.state/"receipt",(verdict+"\n").encode(),0o600)
if __name__=="__main__":main()

