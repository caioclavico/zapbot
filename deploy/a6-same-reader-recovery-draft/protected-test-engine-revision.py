"""Separately signed extension of the official test registered-update transaction."""
import ast
import base64
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess
import sys

HERE=Path(__file__).resolve().parent
PACKAGE=Path("/usr/local/lib/odisseu-a6-test-origin-supervisor")
UPDATER=Path("/usr/local/lib/odisseu-a6-test-successor")
sys.path[:0]=[str(PACKAGE),str(UPDATER),str(HERE)]
import environment_acceptance as a
import environment_approval as approval
import environment_origin_fact_recipes as facts
import environment_rollback_binding_recipes as rollback
import build_test_successor_capsules as capsule
import origin_readback_adapter as docker
import protected_test_first_open as first
import protected_test_opener_reservation as reservations
import protected_test_successor_admission as admit
import protected_test_successor_systemd as live
import protected_test_update_transaction as update
import protected_test_generation_readback as measured
import protected_test_supervisor as supervisor
from same_node_dispatcher import Book
import test_dispatch_unit_contract as unit

DOMAIN=b"odisseu/a6/test-engine-activated-socket-revision/v1\n"
COMP={"protected_test_same_node_actuation.py"}
BASE=a.ROOT/"genesis"
CONTROL=BASE/"dispatcher-control.sock"
INPUT={"first-open-opener-start.json","first-open-opener-start.sig","first-open-opener-intent.json","first-open-opener-intent.sig"}
LEDGER=BASE/"registered-update-book"
INPUT=INPUT|{"opener-reservation.json","opener-reservation.sig"}


def safe_host():
    a.need(os.geteuid()==os.getegid()==0 and Path("/proc/1/comm").read_text().strip()=="systemd",
        "test-socket-revision-not-real-isolated-root")
    supervisor.isolation.require_no_legacy()
    _,_,host,eh=a.enrollment()
    i=a.sha(a.enc(host))
    issuer=a.private(a.AUTH/"issuer.pub")
    trust=a.obj(a.private(a.AUTH/"trust.json"))
    a.need(a.sha(issuer)==trust["issuerPublicSha256"],"test-socket-revision-issuer")
    return i,eh,issuer,a.private(BASE/"attempt.json")


def sock_pin(p):
    info=p.lstat()
    a.need(stat.S_ISSOCK(info.st_mode) and info.st_uid==info.st_gid==0 and
           stat.S_IMODE(info.st_mode)==0o700 and info.st_nlink==1,
           "test-socket-revision-stale-path-kind")
    return [info.st_dev,info.st_ino,info.st_mode,info.st_uid,info.st_gid,info.st_nlink,info.st_ctime_ns]


def read_old_attempt(args, journal, issuer):
    original=a.obj(a.private(args/"first-open-request.json"))
    raw=base64.b64decode(original["admission"],validate=True)
    signed=first.signed(raw);b=first.identity(signed)
    a.verify_signature(first.DOMAIN+raw,base64.b64decode(original["signature"],validate=True),issuer)
    j=a.obj(journal)
    a.need((b["environmentId"],b["originJournalSha256"],b["objectId"],b["definitionSha256"])==
           (j["environmentId"],a.sha(journal),j["objectId"],j["definitionSha256"]),
           "test-engine-revision-other-first-attempt")
    first.never_started(docker.inspect_lab_node(j["objectId"]),b)
    bookroot=BASE/"same-node-dispatch"
    pre="first."+b["objectId"]
    marks=Book(bookroot)
    with marks.lock():
        keys={n:marks.get(pre+"."+n) for n in ("reserved","opener-installed","opener-install-pending",
                 "opener-start-reserved","broker-bind-pending","broker-listening","start-reserved")}
        a.need(all(type(x) is dict for x in keys.values()) and keys["reserved"]==
          {"kind":first.KIND,"runtime":b,"requestSha256":a.sha(raw)} and keys["start-reserved"]==
          {"requestSha256":a.sha(raw),"observeOnlyAfter":True} and
          keys["opener-installed"]==keys["opener-install-pending"] and keys["opener-installed"]["binding"]==b and
          keys["opener-start-reserved"]=={"reservationSha256":a.sha(a.enc(keys["opener-installed"])),"observeOnlyAfter":True}
          and keys["broker-bind-pending"]["reserveSha256"]==keys["broker-listening"]["reserveSha256"]==a.sha(a.enc(keys["reserved"])),
          "test-engine-revision-engine-stage-journal-divergent")
        nonce="nonce."+signed["nonce"]
        a.need(marks.get(nonce)=={"requestSha256":a.sha(raw),"kind":first.KIND} and
          {f.name for f in bookroot.iterdir()}=={"dispatch.lock",nonce}|{pre+"."+n for n in keys},
          "test-engine-revision-conflicting-start-or-delivery-marker")
        book_hashes={n:a.sha(a.private(bookroot/n)) for n in {nonce}|{pre+"."+n for n in keys}}
    birth="opener-birth-"+b["openerSession"]+".json"
    expected_birth=a.obj(a.private(BASE/birth))
    a.need(set(expected_birth)=={"generation","journalSha256","session","reservationSha256","invocation","boot"} and
          (expected_birth["generation"],expected_birth["journalSha256"],expected_birth["session"],expected_birth["boot"])==
          (b["generation"],b["originJournalSha256"],b["openerSession"],b["boot"]) and
          a.sha(a.private(BASE/"opener-reservation.json"))==expected_birth["reservationSha256"] and
          [x.name for x in BASE.glob("opener-birth-*.json")]==[birth] and not any(BASE.glob("opener-exit-*.json")),
          "test-engine-revision-opener-birth-proof-divergent")
    ticket={n:a.private(BASE/n) for n in INPUT}
    a.need(all(ticket[n]==a.private(args/n) for n in {"first-open-opener-start.json","first-open-opener-start.sig",
                                  "first-open-opener-intent.json","first-open-opener-intent.sig"}) and
          ticket["first-open-opener-start.json"]==ticket["opener-reservation.json"] and
          ticket["first-open-opener-start.sig"]==ticket["opener-reservation.sig"],
          "test-engine-revision-prior-inputs-not-exact")
    a.need(not subprocess.check_output(["/usr/bin/docker","ps","-q"],timeout=8).strip(),
           "test-engine-revision-running-container")
    for n in (unit.NAME,unit.OPENER):
        show=supervisor.command(supervisor.SYSTEMCTL,"show","--property=ActiveState,MainPID",n)
        a.need(dict(x.split("=",1) for x in show.splitlines())=={"ActiveState":"inactive","MainPID":"0"},
               "test-engine-revision-existing-service-active")
    for x in (Path("/run/odisseu-test-handoff/handoff.sock"),
              Path("/run/odisseu-release-scope-reader/announcement-scope.sock"),
              Path("/run/odisseu-release-scope-reader/opener-claim.sock")):
        a.need(not os.path.lexists(x),"test-engine-revision-residual-run-socket-unexpected")
    a.need(not any(line.split()[-1]==str(CONTROL) for line in Path("/proc/net/unix").read_text().splitlines()[1:] if line.split()),
           "test-engine-revision-control-still-live")
    # Reconcile against the exact installed verifier; connect() does not emit HTTP.
    import protected_test_same_node_actuation as installed
    conn=installed._UnixEngine()
    try:
        conn.connect()
    except ValueError as exc:
        a.need(str(exc)=="test-actuation-docker-peer-untrusted","test-engine-revision-peer-refusal-not-demonstrated")
    else:
        raise ValueError("test-engine-revision-old-connector-unexpectedly-accepted")
    finally:
        conn.close()
    return {"oldAttempt":b["attempt"],"oldAdmissionSha256":a.sha(raw),"oldGeneration":b["generation"],
            "socket":sock_pin(CONTROL),"inputs":{n:a.sha(v) for n,v in ticket.items()},
            "birth":birth,"birthSha256":a.sha(a.private(BASE/birth)),"book":book_hashes,
            "nodeNeverStarted":True,"engineSlotPresent":True,"engineConnectRefusedBeforeHttp":True}

def rebind(source, dest, old, new, journal, code, issuer, i, eh):
    a.need(old["files"]==new["files"] and old["guardDisposition"]==new["guardDisposition"],
           "test-socket-revision-portable-catalog-changed")
    gen=source/"generation"; out=dest/"generation"
    out.mkdir(mode=0o751); os.chmod(out,0o751)
    r0=a.obj(a.private(source/"generation-manifest.json"))
    n_raw=a.private(HERE/"candidate"/"opener-contract.json")
    d_raw=a.private(HERE/"candidate"/"dispatcher-review.json")
    no, nd=a.obj(n_raw),a.obj(d_raw)
    changes={r0["generation"]:no["generation"],r0["openerContract"]["session"]:no["session"]}
    for name in unit.UNITS:
        if old["units"][name]!=new["units"][name]:
            changes[old["units"][name]]=new["units"][name]
    old_role=a.private(source/"reviews"/"rollback-role.json")
    new_role=a.private(HERE/"candidate"/"rollback-role.json")
    changes[a.sha(old_role)]=a.sha(new_role)
    def replace(obj):
        if isinstance(obj,str):return changes.get(obj,obj)
        if isinstance(obj,dict):return {k:replace(v) for k,v in obj.items()}
        if isinstance(obj,list):return [replace(x) for x in obj]
        return obj
    profile=a.private(gen/rollback.PROFILE)
    changes[a.sha(profile)]=a.sha(a.enc(replace(a.obj(profile))))
    newunit=a.private(HERE/"candidate"/"opener.unit")
    panel=a.private(HERE/"candidate"/"test-panel-approval.json")
    files={}
    for n,(h,mode) in r0["files"].items():
        raw=measured.checked(gen/n,mode)
        a.need(a.sha(raw)==h,"test-socket-revision-confirmed-member-drift")
        if n==approval.APPROVED_READER:
            raw=approval.render_reader(approval.require_valid_panel(eh,i,journal,panel),panel)
        elif n=="guarded/odisseu-a6-scope-opener.service":
            raw=newunit
        elif n not in old["files"] and n.endswith(".json"):
            obj=a.obj(raw); new_obj=replace(obj)
            if new_obj!=obj: raw=a.enc(new_obj)
        elif n not in old["files"] and n.endswith(".py"):
            raw_tree=ast.parse(raw)
            if len(raw_tree.body)==1 and isinstance(v:=raw_tree.body[0],ast.Assign) and isinstance(v.targets[0],ast.Name) and v.targets[0].id=="RECORD":
                rec=ast.literal_eval(v.value)
                r=replace(rec)
                if r!=rec:
                    raw=facts.encode(n,r["binding"],r["fact"])
        p=out/n
        p.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
        if p.parent==out/"guarded":os.chmod(p.parent,0o711)
        a.write_new(p,raw);os.chmod(p,mode)
        files[n]=[a.sha(raw),mode]
    q=a.enc({"generation":no["generation"],"files":files,"openerUnitSha256":a.sha(newunit),
            "openerContract":no,"dispatcherContract":nd})
    a.write_new(out/"generation-manifest.json",q)
    a.write_new(dest/"generation-manifest.json",q)
    a.write_new(dest/"helper.py",a.private(source/"helper.py"))
    for sub in ("reviews","units"):(dest/sub).mkdir(mode=0o700)
    for n in admit.FIXED_REVIEW_FILES:
        a.write_new(dest/"reviews"/n,a.private(HERE/"candidate"/n))
    for n,nm in ((unit.SUPERVISOR,"supervisor.unit"),(unit.OPENER,"opener.unit"),(unit.NAME,"dispatcher.unit")):
        a.write_new(dest/"units"/n,a.private(HERE/"candidate"/nm))
    got=capsule.capsule(dest,i,journal,issuer,old["guardDisposition"],eh)
    measured.tree(out,files,q)
    return got


def read_prior(tid,rev,i,journal,issuer):
    prior=a.ROOT/"registered-update-inputs"/tid
    raw=a.private(prior/"review.json")
    r=admit.read_review(raw,a.private(prior/"review.sig",128),issuer,i,journal)
    rec=admit.transaction_record(r,raw)
    stamp={"intentSha256":a.sha(a.enc({"record":rec,"commitRequested":True}))}
    b=Book(LEDGER)
    with b.lock():
        a.need(b.get("candidate-update."+tid+".committed")==stamp and r["commitRequested"] is True and
               r["candidateGeneration"]==rev["baseGeneration"] and
               r["candidate"]["generationManifestSha256"]==rev["base"]["generationManifestSha256"],
               "test-socket-revision-predecessor-not-committed")
    return prior/"candidate",a.sha(raw),stamp


def prepare(prior_id):
    i,eh,issuer,journal=safe_host()
    m0,live_id=supervisor.signed_manifest()
    a.need(i==live_id,"test-socket-revision-current-enrollment")
    m1=a.obj(a.private(HERE/"candidate"/"portable-review.json"))
    a.need({n for n in m0["implementation"] if m0["implementation"][n]!=m1["implementation"][n]}==COMP and
           all(a.sha(a.private(HERE/"candidate"/n))==m1["implementation"][n] for n in COMP),
           "test-socket-revision-signed-component-boundary")
    r0=(BASE/"current").resolve(strict=True)
    raw=a.private(r0/"generation-manifest.json")
    measured.read_generation(r0.name,raw,m0["guardDisposition"],m0["units"])
    first_report=read_old_attempt(HERE/"old-attempt",journal,issuer)
    a.need(first_report["oldGeneration"]==r0.name,"test-socket-revision-old-opening-not-for-predecessor")
    prior_path,prior_sha,prior_stamp=read_prior(prior_id,{"baseGeneration":r0.name,
        "base":{"generationManifestSha256":a.sha(raw)}},i,journal,issuer)
    a.need(a.private(prior_path/"generation-manifest.json")==raw,"test-socket-revision-active-manifest-drift")
    p0=capsule.capsule(prior_path,i,journal,issuer,m0["guardDisposition"],eh)
    tid=secrets.token_hex(32)
    loc=a.ROOT/"registered-update-inputs"/tid
    loc.mkdir(mode=0o700)
    shutil.copytree(prior_path,loc/"base")
    dest=loc/"candidate";dest.mkdir(mode=0o700)
    p1=rebind(prior_path,dest,m0,m1,journal,COMP,issuer,i,eh)
    stable={n:a.sha(a.private(a.ROOT/n)) for n in admit.STABLE_BASE}
    for side in ("base","candidate"): (loc/"code"/side).mkdir(parents=True,mode=0o700)
    for n in COMP:
        old=a.private(PACKAGE/n)
        a.need(a.sha(old)==m0["implementation"][n],"test-socket-revision-old-implementation-drift")
        a.write_new(loc/"code"/"base"/n,old)
        a.write_new(loc/"code"/"candidate"/n,a.private(HERE/"candidate"/n))
    for suffix in (".json",".sig"):a.write_new(loc/("candidate-credential-scope"+suffix),a.private(HERE/"candidate"/("candidate-credential-scope"+suffix)))
    rev={"kind":admit.KIND,"environment":"test","environmentId":i,"originJournalSha256":a.sha(journal),
         "transaction":tid,"baseGeneration":p0["generation"],"candidateGeneration":p1["generation"],
         "base":p0["pins"],"candidate":p1["pins"],"stableBase":stable,"commitRequested":True,
         "updater":{n:a.sha(a.private(UPDATER/n)) for n in admit.UPDATER},
         "candidateCredentialScopeSha256":a.sha(a.private(loc/"candidate-credential-scope.json"))}
    admit.checked_delta(rev,p0["manifest"],p1["manifest"],m0["guardDisposition"])
    record=a.enc(rev);a.write_new(loc/"review.json",record)
    auth=a.enc({"kind":"TEST_REGISTERED_ENGINE_SOCKET_REVISION_V1","environmentId":i,
                "journalSha256":a.sha(journal),"reviewSha256":a.sha(record),
                "implementationSha256":a.sha(a.private(Path(__file__))),"componentSet":sorted(COMP),
                "priorTransaction":prior_id,"priorReviewSha256":prior_sha,"priorStamp":prior_stamp,
                "oldOpening":first_report})
    a.write_new(loc/"socket-review.json",auth)
    print(json.dumps({"review":base64.b64encode(record).decode(),"socketReview":base64.b64encode(auth).decode(),
                      "transaction":tid,"reconciledNeverStarted":True,"newGenerationStaged":True}))


class Revised(live.SystemdSuccessor):
    def __init__(self,folder,raw,sig,issuer,i,journal,r,auth):
        self.folder=folder;self.raw=raw;self.signature=sig;self.issuer=issuer
        self.ident=i;self.journal=journal;self.r=r;self.auth=auth
        self.record=admit.transaction_record(r,raw)
        self.disposition=a.obj(a.private(live.GUARD))["guards"]
        self.data={side:self._read_image(side) for side in ("base","candidate")}
        admit.checked_delta(r,self.data["base"]["manifest"],self.data["candidate"]["manifest"],self.disposition)
        admit.verify_credential_scope(a.private(folder/"candidate-credential-scope.json"),
            a.private(folder/"candidate-credential-scope.sig",128),issuer,r,i,journal,
            self.data["candidate"]["manifest"]["openerContract"]["session"])
        left=self.data["base"]["implementation"]; right=self.data["candidate"]["implementation"]
        a.need(left.keys()==right.keys()==supervisor.IMPLEMENTATION and {n for n in left if left[n]!=right[n]}==COMP,
               "test-socket-revision-other-implementation-changed")
        for side in ("base","candidate"):
            item=self.data[side]
            for name in COMP:
                raw=a.private(folder/"code"/side/name)
                a.need(a.sha(raw)==item["implementation"][name],"test-socket-revision-live-component-drift")
                item["targets"][PACKAGE/name]=(raw,0o600)

    def check_binding(self,record):
        i,_,issuer,journal=safe_host()
        a.need(record==self.record and i==self.ident and journal==self.journal and issuer==self.issuer and
               a.private(self.folder/"review.json")==self.raw and a.private(self.folder/"review.sig")==self.signature and
               all(a.sha(a.private(a.ROOT/n))==h for n,h in self.r["stableBase"].items()) and self._no_running(),
               "test-socket-revision-live-binding-divergent")
        a.need(a.sha(a.private(BASE/"attempt.json"))==self.auth["journalSha256"] and
               a.private(BASE/"engine-start-reconciled"/(self.auth["oldOpening"]["oldAttempt"]+".json"))==a.enc(self.auth["oldOpening"]),
               "test-socket-revision-reconciliation-missing")
        return True


def apply(tid):
    i,eh,issuer,journal=safe_host()
    a.need(admit.hex64(tid),"test-socket-revision-transaction")
    folder=a.ROOT/"registered-update-inputs"/tid
    raw=a.private(folder/"review.json");sig=a.private(folder/"review.sig",128)
    r=admit.read_review(raw,sig,issuer,i,journal)
    authraw=a.private(folder/"socket-review.json")
    a.verify_signature(DOMAIN+authraw,a.private(folder/"socket-review.sig",128),issuer)
    auth=a.obj(authraw)
    a.need(set(auth)=={"kind","environmentId","journalSha256","reviewSha256","implementationSha256",
            "componentSet","priorTransaction","priorReviewSha256","priorStamp","oldOpening"} and
          auth["kind"]=="TEST_REGISTERED_ENGINE_SOCKET_REVISION_V1" and auth["componentSet"]==sorted(COMP) and
          (auth["environmentId"],auth["journalSha256"],auth["reviewSha256"],auth["implementationSha256"])==
          (i,a.sha(journal),a.sha(raw),a.sha(a.private(Path(__file__)))) and r["transaction"]==tid and
          r["commitRequested"] is True and all(a.sha(a.private(UPDATER/n))==h for n,h in r["updater"].items()),
          "test-socket-revision-registration-divergent")
    _,ps,stamp=read_prior(auth["priorTransaction"],r,i,journal,issuer)
    a.need((ps,stamp)==(auth["priorReviewSha256"],auth["priorStamp"]),
           "test-socket-revision-prior-proof-divergent")
    adapter=Revised(folder,raw,sig,issuer,i,journal,r,auth)
    a.need(adapter._exact("base"),"test-socket-revision-base-not-selected")
    found=read_old_attempt(HERE/"old-attempt",journal,issuer)
    a.need(found==auth["oldOpening"],"test-socket-revision-prior-attempt-drift")
    archive=BASE/"engine-start-reconciled"
    archive.mkdir(mode=0o700,exist_ok=True);a.private_dir(archive)
    destination=archive/found["oldAttempt"]
    destination.mkdir(mode=0o700)
    # Move only the known, inactive filesystem socket and exact expired inputs;
    # the old Engine journal stays untouched. No fresh ticket is created here.
    a.need(read_old_attempt(HERE/"old-attempt",journal,issuer)==found,"test-socket-revision-pre-archive-drift")
    for n in sorted(INPUT):os.rename(BASE/n,destination/n)
    birth=found["birth"]
    a.need(a.sha(a.private(BASE/birth))==found["birthSha256"],"test-engine-revision-opener-birth-drift")
    os.rename(BASE/birth,destination/birth)
    oldbook=BASE/"same-node-dispatch"
    a.need(all(a.sha(a.private(oldbook/n))==h for n,h in found["book"].items()),
           "test-engine-revision-old-book-drift")
    os.rename(oldbook,destination/oldbook.name)
    oldbook.mkdir(mode=0o700)
    a.need(sock_pin(CONTROL)==found["socket"],"test-socket-revision-stale-socket-replaced")
    os.rename(CONTROL,destination/CONTROL.name)
    supervisor.sync_dir(destination);supervisor.sync_dir(BASE)
    a.write_new(archive/(found["oldAttempt"]+".json"),a.enc(found))
    result=update.run_update(Book(LEDGER),adapter,adapter.record,commit=True)
    a.need(result=="committed-kept","test-socket-revision-update-not-committed")
    print("signed-engine-revision:committed-kept; prior-start:reconciled-never-started; prior-start-replayed:false")


if __name__=="__main__":
    try:
        a.need(len(sys.argv)==3 and sys.argv[1] in {"prepare","apply"},"test-socket-revision-entry-arguments")
        (prepare if sys.argv[1]=="prepare" else apply)(sys.argv[2])
    except Exception as err:
        import traceback
        for f in traceback.extract_tb(err.__traceback__)[-4:]:print(Path(f.filename).name+":"+str(f.lineno)+":"+f.name,file=sys.stderr)
        label=str(err)
        print("SOCKET_REVISION_REFUSED:"+label if re.fullmatch("[a-z0-9-]+",label) else "SOCKET_REVISION_REFUSED:"+type(err).__name__,file=sys.stderr)
        sys.exit(1)
