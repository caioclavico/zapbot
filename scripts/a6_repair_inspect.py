"""Root-only history inspection on a third disposable copy; never release authority."""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import select
import stat
import subprocess
import tempfile
import time
import uuid

import a6_operational_baseline as baseline
import a6_repair_backup as backup
import a6_repair_physical as physical
from a6_operational_window import github_hold
from a6_recovery_admission import GUARD, require_recovery_clear
from a6_snapshot_window_host import CURRENT_ADMIN
from a6_snapshot_backup import digest
from a6_rollback_replacement import Book, need
from a6_post_v3_backup import AUDIT_MAVEN_META_TMPFS

AUTH = "autorizar-inspecao-historica-isolada-a6"
IMAGE = "sha256:8ffe2daf211b68d10c3e4d0f0725a81894d369b5310e7191c69d98560ee3c3b8"
CODE = {
    "a6_repair_xp_reconciliation.clj": "706a48056fcb17d190f4151aa991b2b3b10a93d82273df99a70aeafc28726056",
    "a6_repair_professor_xp_history.clj": "0b843f549c53aeb853acab5706b66ecb889b14d7bf3266b6a41774c394a98389",
    "a6_repair_inspect.clj": "d552a9165f38351a6fabb78686bd958d0f72270b8e2bcaed493b6e984c2c9a83",
}
HEX = re.compile(r"[0-9a-f]{64}\Z")
GIB = 1 << 30
CLAIM = "repair-inspection-claim.json"
RESULT = "repair-inspection-result.json"

def _read_commitment(raw):
    need(isinstance(raw, str) and len(raw) <= 64*1024, "repair_inspection_output_refused")
    # JVM may emit startup notices. Only final line is parsed/exported.
    lines = raw.splitlines()
    need(bool(lines), "repair_inspection_output_refused")
    def unique(pairs):
        result={}
        for key,value in pairs:
            need(key not in result,"repair_inspection_output_refused")
            result[key]=value
        return result
    value = json.loads(lines[-1],object_pairs_hook=unique)
    if value == {"status": "UNPROVEN"}:
        return value
    need(type(value) is dict and set(value) == {"status","blocked","reason","planSha256"}
         and value["status"] == "MIRROR_ONLY_CANDIDATE"
         and type(value["blocked"]) is int and value["blocked"] == 1
         and value["reason"] == "partial-v3-progress"
         and type(value["planSha256"]) is str and HEX.fullmatch(value["planSha256"]),
         "repair_inspection_output_refused")
    return value

def _capacity(dest, source):
    size = sum(p.stat().st_size for p in source.rglob("*") if p.is_file())
    need(shutil.disk_usage(dest).free >= size + GIB, "repair_inspection_space_refused")
    data = Path("/proc/meminfo").read_text()
    rows = re.findall(r"^MemAvailable:\s+([0-9]+) kB$", data, re.M)
    need(len(rows)==1 and int(rows[0])*1024 >= 3*GIB, "repair_inspection_memory_refused")

def _observe(window, stable):
    need(stable(), "repair_inspection_guard_changed")
    raw = baseline._private_root_file(baseline.ACTIVE_BASELINE)
    doc = baseline._checked_seal(raw)
    edge = doc.get(baseline.REPAIR_REOPEN_FIELD)
    need(type(edge) is dict and edge.get("repairWindow")==window
         and doc["sequence"]==12 and doc["state"]["botVersion"]=="0.24.0",
         "repair_inspection_seal_refused")
    evidence=edge["evidence"]
    need(evidence.get("physicalBackupVerified") is True and evidence.get("jvmShutdown") is True
         and all(evidence.get(k) is False for k in backup.NO_AUTHORITY),
         "repair_inspection_no_physical_proof")
    checked=baseline.verify_active_baseline(expected_topology="canonical",allow_repair_only=True)
    need(checked["verified"] is True and checked["baselineSha256"]==doc["baselineSha256"]
         and checked["currentJvm"]==IMAGE and checked["state"]["hold"]=="true",
         "repair_inspection_runtime_refused")
    prior,_=baseline._repair_predecessor(doc,baseline.ARCHIVE_DIR,baseline.HISTORICAL_ORIGIN)
    plan,_,_=baseline._historical_success_root_binding(prior["state"]["provenance"],prior["state"])
    need(plan["jvmDigest"]==IMAGE and plan["system"]=="odisseu-m90-core" and plan["database"]=="core",
         "repair_inspection_plan_refused")
    dest=backup.ROOT/window; book=Book(dest)
    intent=book.read(backup.INTENT); claim=book.read(physical.STARTED)
    result=physical.verify_physical_receipt(dest,intent,digest(claim["journal"]),digest(claim["exit"]))
    need(digest(result)==evidence["physicalReceiptSha256"] and result.get("physicalManifestVerified") is True
         and result.get("restoreIsolated") is True and result.get("sourcePreserved") is True
         and all(result.get(k) is False for k in backup.NO_AUTHORITY)
         and baseline._private_root_file(baseline.ACTIVE_BASELINE)==raw and stable(),
         "repair_inspection_physical_refused")
    return doc["baselineSha256"], digest(result), dest/"restore-isolated"

def _verified_assets(generation):
    assets={}
    for name, expected in CODE.items():
        fd=os.open(generation/name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        with os.fdopen(fd,"rb") as f:
            info=os.fstat(f.fileno())
            need(stat.S_ISREG(info.st_mode) and info.st_uid==0 and info.st_gid==0
                 and info.st_nlink==1 and not (info.st_mode&0o022)
                 and 0<info.st_size<=2*1024*1024,"repair_inspection_asset_refused")
            raw=f.read(2*1024*1024+1)
        need(len(raw)==info.st_size and hashlib.sha256(raw).hexdigest()==expected,"repair_inspection_asset_refused")
        assets[name]=raw
    return assets

def _assets(generation, code):
    for name, raw in _verified_assets(generation).items():
        with os.fdopen(os.open(code/name,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o400),"wb") as out:
            out.write(raw)

def _run(args, timeout=30):
    # Bound stdout even if a subprocess emits unexpected content. No raw
    # output or stderr is persisted or exported. A killed Docker CLI does
    # NOT establish container absence; the named-container guard handles it.
    deadline=time.monotonic()+timeout
    with subprocess.Popen(args,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                          stdin=subprocess.DEVNULL,
                          env={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","LANG":"C.UTF-8"}) as proc:
        chunks=[];size=0
        try:
            while True:
                remaining=deadline-time.monotonic()
                need(remaining>0,"repair_inspection_process_timeout")
                readable,_,_=select.select([proc.stdout],[],[],remaining)
                need(bool(readable),"repair_inspection_process_timeout")
                chunk=os.read(proc.stdout.fileno(),8192)
                if not chunk:break
                size+=len(chunk)
                need(size<=64*1024,"repair_inspection_output_refused")
                chunks.append(chunk)
            remaining=deadline-time.monotonic()
            need(remaining>0,"repair_inspection_process_timeout")
            return subprocess.CompletedProcess(args,proc.wait(timeout=remaining),b"".join(chunks).decode("utf-8",errors="strict"))
        except BaseException:
            if proc.poll() is None:proc.kill()
            proc.wait(timeout=5)
            raise

def _absent(name):
    r=_run(["docker","ps","-a","--filter","name=^/"+name+"$","--format","{{.Names}}"])
    return r.returncode==0 and not r.stdout.strip()

def _inspect_copy(generation, root, source, stable):
    # Book's root path is root-owned 0700. Third copy never aliases retained copies.
    Book(root)
    # An uncertain prior inspection is a blocker, not a reason to repeat
    # a heavy audit or reuse its disposable bind.
    existing=_run(["docker","ps","-a","--filter","name=^/odisseu-a6-repair-inspect-","--format","{{.Names}}"])
    need(existing.returncode==0 and not existing.stdout.strip() and not any(root.glob("inspect-*")),
         "repair_inspection_prior_uncertain")
    files=physical._tree(source)
    _capacity(root,source)
    need(stable(),"repair_inspection_guard_changed")
    tmp=Path(tempfile.mkdtemp(prefix="inspect-",dir=root))
    name="odisseu-a6-repair-inspect-"+uuid.uuid4().hex
    launched=False
    try:
        data=tmp/"data";code=tmp/"code";code.mkdir(mode=0o700)
        _assets(generation,code)
        physical._copy(source,data,files)
        need(stable() and physical._tree(source)==files and physical._tree(data)==files,
             "repair_inspection_copy_divergent")
        image=_run(["docker","image","inspect","--format","{{.Id}}",IMAGE])
        need(image.returncode==0 and image.stdout.strip()==IMAGE and _absent(name),
             "repair_inspection_image_refused")
        # Exact local image, no network, no socket, no host secrets, no writes
        # except the third disposable copy and bounded ephemeral tmpfs.
        expression=('(load-file "/audit-code/a6_repair_xp_reconciliation.clj") '
                    '(load-file "/audit-code/a6_repair_professor_xp_history.clj") '
                    '(load-file "/audit-code/a6_repair_inspect.clj") '
                    '(a6.repair-inspect/-main) (System/exit 0)')
        command=["docker","run","--name",name,"--rm","--pull=never","--network=none",
                 "--read-only","--cap-drop=ALL","--security-opt=no-new-privileges",
                 "--user=0:0","--memory=2g","--memory-swap=2g","--cpus=1.0","--pids-limit=256","--log-driver=none",
                 "--tmpfs=/tmp:rw,nosuid,nodev,size=256m,mode=1777",AUDIT_MAVEN_META_TMPFS,
                 "--workdir=/tmp","--env=POKEMON_PROGRESSIVE_XP_V3=true",
                 "--env=CLJ_JVM_OPTS=-Daether.syncContext.named.factory=rwlock-local",
                 "--mount=type=bind,src="+str(data)+",dst=/audit-storage",
                 "--mount=type=bind,src="+str(code)+",dst=/audit-code,readonly",
                 "--entrypoint=sh",IMAGE,"-c",'cp /app/deps.edn ./deps.edn && exec clojure "$@"',
                 "repair-inspect","-Srepro","-Sdeps",
                 '{:paths ["/app/apps/odisseu/src" "/app/shared/persistence/src" "/app/modules/pokemon/domain" "/app/modules/pokemon/infrastructure"]}',
                 "-M","-e",expression]
        need(stable(),"repair_inspection_guard_changed")
        launched=True
        result=_run(command,timeout=240)
        need(result.returncode==0 and _absent(name) and stable()
             and physical._tree(source)==files,"repair_inspection_process_refused")
        return _read_commitment(result.stdout)
    finally:
        # A timeout/unknown Docker state is not permission to delete its bind.
        if not launched or _absent(name):
            physical._no_nested_mounts(tmp,physical._mountinfo())
            shutil.rmtree(tmp)

def _one_shot(window,generation,stable):
    # Both existing coordinator locks are held by main. Each call freshly
    # verifies root physical evidence and pinned code; no caller-supplied proof.
    before=_observe(window,stable)
    _verified_assets(generation)
    need(stable(),"repair_inspection_guard_changed")
    baseline_sha,physical_sha,source=before
    need(HEX.fullmatch(baseline_sha) and HEX.fullmatch(physical_sha)
         and HEX.fullmatch(generation.name) and source==backup.ROOT/window/"restore-isolated","repair_inspection_claim_refused")
    book=Book(backup.ROOT/window)
    claim={"kind":"a6-repair-inspection-claim-v1","window":window,"baselineSequence":12,
           "baselineSha256":baseline_sha,"physicalReceiptSha256":physical_sha,
           "imageDigest":IMAGE,"adminBundleSha256":generation.name,
           "codeSha256":dict(CODE),**backup.NO_AUTHORITY}
    existing=book.read(CLAIM); result=book.read(RESULT)
    def expected(aggregate):
        return {"kind":"a6-repair-inspection-result-v1","claimSha256":digest(claim),
                "baselineSequence":12,"baselineSha256":baseline_sha,
                "physicalReceiptSha256":physical_sha,"imageDigest":IMAGE,
                "adminBundleSha256":generation.name,"codeSha256":dict(CODE),"aggregate":aggregate,**backup.NO_AUTHORITY}
    def recheck():
        _verified_assets(generation)
        need(stable() and _observe(window,stable)==before and stable(),
             "repair_inspection_proof_changed")
        observed_claim=book.read(CLAIM)
        need(observed_claim==claim
             and all(observed_claim.get(k) is False for k in backup.NO_AUTHORITY),
             "repair_inspection_proof_changed")
    if existing is not None:
        # Partial/unknown execution cannot be repeated. A completed receipt
        # is read-only replay only, with strict payload and current proof.
        need(existing==claim and all(existing.get(k) is False for k in backup.NO_AUTHORITY)
             and type(result) is dict,"repair_inspection_attempt_consumed")
        aggregate=_read_commitment(json.dumps(result.get("aggregate"),separators=(",",":")))
        need(result==expected(aggregate) and all(result.get(k) is False for k in backup.NO_AUTHORITY),
             "repair_inspection_result_unverified")
        recheck()
        need(book.read(RESULT)==result,"repair_inspection_result_unverified")
        return aggregate
    need(result is None and stable() and _observe(window,stable)==before and stable(),
         "repair_inspection_claim_refused")
    # A read-only resource preflight must not consume the attempt. Repeat
    # physical proof and exact assets after measuring and before the claim.
    _capacity(backup.ROOT,source)
    _verified_assets(generation)
    need(stable() and _observe(window,stable)==before and stable()
         and book.read(CLAIM) is None and book.read(RESULT) is None,
         "repair_inspection_claim_refused")
    # Durable claim BEFORE third copy/container; _inspect_copy independently
    # rechecks capacity in case resources changed after this admission.
    book.seal(CLAIM,claim)
    recheck()
    aggregate=_inspect_copy(generation,backup.ROOT,source,stable)
    aggregate=_read_commitment(json.dumps(aggregate,separators=(",",":")))
    recheck()
    receipt=expected(aggregate)
    need(book.read(RESULT) is None and stable(),"repair_inspection_result_unverified")
    book.seal(RESULT,receipt)
    recheck()
    need(book.read(RESULT)==receipt,"repair_inspection_result_unverified")
    return aggregate


def main(window,authorization):
    need(os.geteuid()==0 and os.uname().nodename.split(".")[0]==backup.VM["hostname"]
         and backup.WINDOW.fullmatch(window) and authorization==AUTH,
         "repair_inspection_authorization_refused")
    generation=CURRENT_ADMIN.resolve(strict=True)
    need(Path(__file__).resolve(strict=True).parent==generation and HEX.fullmatch(generation.name),
         "repair_inspection_generation_refused")
    operator=pwd.getpwnam("caioclavico")
    with baseline._completed_existing_lock(baseline.WINDOW_STATE/"a6-window.lock",operator.pw_uid,window_operator=operator) as win, \
         baseline._completed_existing_lock(GUARD/"announcer-resume.lock",0) as ann:
        hold=github_hold()
        raw=baseline._private_root_file(baseline.ACTIVE_BASELINE)
        def stable():
            require_recovery_clear(GUARD)
            return win() and ann() and hold.read()=="true" and CURRENT_ADMIN.resolve(strict=True)==generation and baseline._private_root_file(baseline.ACTIVE_BASELINE)==raw
        return _one_shot(window,generation,stable)
