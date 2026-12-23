"""Admit the current boot of the already selected isolated test generation."""
import os, sys, stat, fcntl, json, re, subprocess
from pathlib import Path
PACKAGE=Path("/usr/local/lib/odisseu-a6-test-origin-supervisor")
UPDATER=Path("/usr/local/lib/odisseu-a6-test-successor")
here=Path(__file__).resolve().parent
sys.path[:0]=[str(PACKAGE),str(UPDATER),str(here)]
import environment_acceptance as a
import origin_readback_adapter as docker
import protected_test_first_open as first
import protected_test_generation_readback as readback
import protected_test_supervisor as supervisor
import test_dispatch_unit_contract as units
import protected_test_opener_noexec as readiness
import protected_test_broker_layout as layout
import test_opener_contract as opener
import protected_test_opener_hook as hook

DOMAIN=b"odisseu/a6/test-pairing-cold-boot/v1\n"

def empty_dir(p,uid,gid,mode,allowed_lock=False):
    if not os.path.lexists(p):
        p.mkdir(mode=mode)
        os.chown(p,uid,gid,follow_symlinks=False)
        os.chmod(p,mode,follow_symlinks=False)
    s=p.lstat()
    a.need(p.resolve(strict=True)==p and stat.S_ISDIR(s.st_mode) and
           (s.st_uid,s.st_gid,stat.S_IMODE(s.st_mode))==(uid,gid,mode) and all(allowed_lock and q.name=="dispatch.lock" and q.is_file() and not q.is_symlink() and
                 q.lstat().st_size==0 and q.lstat().st_uid==q.lstat().st_gid==0 and
                 stat.S_IMODE(q.lstat().st_mode)==0o600 for q in p.iterdir()),
           "test-pairing-runtime-directory-not-fresh")

def run():
    a.need(os.geteuid()==os.getegid()==0 and Path("/proc/1/comm").read_text().strip()=="systemd",
           "test-pairing-boot-not-isolated-systemd-root")
    supervisor.isolation.require_no_legacy()
    m,ident=supervisor.signed_manifest()
    _,_,host,eh=a.enrollment()
    g=a.ROOT/"genesis"
    journal=a.private(g/"attempt.json")
    review_raw=a.private(here/"boot-review.json")
    review=a.obj(review_raw)
    issuer=a.private(a.AUTH/"issuer.pub")
    a.verify_signature(DOMAIN+review_raw,a.private(here/"boot-review.sig",128),issuer)
    current=g/"current"; stage=current.resolve(strict=True)
    generation=opener.generation_key(m,ident,journal)
    a.need(review=={"kind":"TEST_PAIRING_COLD_BOOT_V1","environment":"test","environmentId":ident,
                "enrollmentSha256":eh,"generation":generation,"originJournalSha256":a.sha(journal),
                "implementationSha256":a.sha(a.private(Path(__file__))),
                "credentialsGateSha256":a.sha(a.private(here/"protected_test_opener_noexec.py"))}
           and stage==opener.RELEASES/generation and current.is_symlink() and current.lstat().st_uid==0,
           "test-pairing-cold-boot-review-divergent")
    with os.fdopen(os.open(g/"origin.lock",os.O_RDONLY|os.O_NOFOLLOW),"rb") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        clean=subprocess.check_output(["/usr/bin/docker","ps","-q"],timeout=8)
        a.need(clean==b"","test-pairing-unexpected-live-container")
        raw=a.private(stage/"generation-manifest.json")
        readback.read_generation(generation,raw,m["guardDisposition"],m["units"])
        manifest=a.obj(raw)
        a.need(a.obj(a.private(stage/"guarded/production-rehearsal-proof.json"))["state"]=="pending",
               "test-pairing-active-proof-not-pending")
        origin=a.obj(journal)
        row=docker.inspect_lab_node(origin["objectId"])
        c=manifest["openerContract"]
        boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        binding={"environment":"test","environmentId":ident,"generation":generation,
           "originJournalSha256":a.sha(journal),"objectId":origin["objectId"],"imageDigest":origin["imageDigest"],
           "definitionSha256":origin["definitionSha256"],"openerSession":c["session"],"boot":boot}
        first.never_started(row,binding)
        a.need(not any((a.ROOT/"node-session").iterdir()) and
               not any(g.glob("opener-birth-*")) and not any(g.glob("opener-exit-*")) and
               not any(os.path.lexists(g/p) for p in ("opener-reservation.json","opener-reservation.sig",
                    "dispatcher-control.sock","first-open-opener-start.json","first-open-opener-start.sig",
                    "first-open-opener-intent.json","first-open-opener-intent.sig")),
               "test-pairing-lab-already-reserved-or-not-empty")
        prior=g/"socket-first-reconciled"
        receipts=sorted(x for x in prior.glob("*.json"))
        a.need(len(receipts)==1 and a.obj(a.private(receipts[0]))["nodeNeverStarted"] is True and
               a.obj(a.private(receipts[0]))["noReservation"] is True,"test-pairing-reconciled-prior-required")
        empty_dir(g/"same-node-dispatch",0,0,0o700,allowed_lock=True)
        empty_dir(layout.ROOT,0,1000,0o750)
        empty_dir(hook.SCOPE,1000,1000,0o700)
        readiness.credentials_gate(runtime=True)
        noexec_root=g/"opener-noexec-reconciled"
        accepted=list(noexec_root.glob("*/archived-kept.json"))
        a.need(len(accepted)==1 and a.obj(a.private(accepted[0]))["terminalCause"]=="systemd-user-before-exec",
               "test-pairing-opener-failed-reservation-not-reconciled")
        fact=g/"opener-host-fact.json"
        old=a.obj(a.private(fact))
        a.need(set(old)=={"kind","host","boot","environmentId"} and
               old["kind"]=="TEST_OPENER_BOOT_BOUND_HOST_V1" and old["host"]==host and old["environmentId"]==ident,
               "test-pairing-earlier-boot-host-divergent")
        if old["boot"]!=boot:
            tmp=g/".pairing-opener-boot.pending"
            a.write_new(tmp,a.enc(old|{"boot":boot}))
            os.replace(tmp,fact)
            supervisor.sync_dir(g)
        a.need(hook.boot_bound_host_fact()==host,"test-pairing-new-boot-not-observed")
        return {"bootBound":True,"threeRuntimeDirectoriesReady":True,
                "privateBinding":binding,"openerUnitSha256":m["units"][units.OPENER]}
try:
    print(json.dumps(run(),sort_keys=True))
except Exception as e:
    import traceback
    for f in traceback.extract_tb(e.__traceback__)[-4:]:
        print("stage:"+Path(f.filename).name+":"+str(f.lineno)+":"+f.name,file=sys.stderr)
    label=str(e)
    print("COLD_BOOT_DENIED:"+label if re.fullmatch("[a-z0-9-]+",label) else "COLD_BOOT_DENIED:"+type(e).__name__,file=sys.stderr)
    sys.exit(1)
