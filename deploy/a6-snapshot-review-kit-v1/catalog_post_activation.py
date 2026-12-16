"""Exact-generation review adapter. No caller-defined commands or acceptance booleans."""
import json, os, re, stat, secrets, subprocess
from pathlib import Path, PurePosixPath
from permissions_host import get, req, sha, enc

PROTOCOL = "odisseu-a6-exact-post-activation-review-v1"
HEX = re.compile(r"[a-f0-9]{64}\Z")
GUARDED_EXECUTORS = {"a6_production_deploy.py","a6_supervised_deploy.py","a6_post_v3_upgrade.py"}
MEASURED_HELPER_FILES = {
 "a6_root_backup.py","a6_container_residues.py","a6_retained_rollback.py",
 "a6_rollback_replacement.py","a6_snapshot_archive_link.py","a6_snapshot_backup.py",
 "a6_fresh_snapshot_emission.py","a6_snapshot_audit_coordinator.py",
}
# This evidence is from a disposable Datomic run, never a production receipt.
# A production registration must independently pin its reviewed bytes.
REQUIRED_LAB = {"cold-exit","snapshot-and-restore","logical-audit","proof-and-archive","negative-proofs"}

def _review_files(state):
    pin=state/"catalog-review.pin"; review=state/"catalog-review.json"
    if not os.path.lexists(pin) or not os.path.lexists(review):
        raise ValueError("catalog-production-post-activation-review-not-bound")
    hp=get(pin,0o600)
    raw=get(review,0o600)
    req(hp==sha(raw).encode()+b"\n","catalog-review-pin-divergent")
    obj=json.loads(raw)
    req(type(obj) is dict and set(obj)=={
        "protocol","target","manifestSha256","launcherSha256","guarded","executors","helpers","labEvidence","inventory"
    } and enc(obj)==raw and obj["protocol"]==PROTOCOL,"catalog-review-schema")
    return obj,sha(raw)

def _inventory(path):
    out={}
    for f in path.rglob("*"):
        n=f.relative_to(path).as_posix()
        st=f.lstat()
        req("__pycache__" not in PurePosixPath(n).parts and not n.endswith((".pyc",".pyo")),
            "catalog-review-unsealed-bytecode")
        if stat.S_ISDIR(st.st_mode):continue
        mode=stat.S_IMODE(st.st_mode)
        req(mode in (0o600,0o644),"catalog-review-inventory-mode")
        out[n]={"sha256":sha(get(f,mode)),"mode":mode}
    return out

def _shape(obj, i):
    req(obj["target"]==i.next and obj["manifestSha256"]==sha(i.man)
        and i.next=="releases/"+sha(i.man),"catalog-review-other-generation")
    req(obj["launcherSha256"]==sha(i.files["launcher"]),"catalog-review-launcher-divergent")
    inv=obj["inventory"]; guard=obj["guarded"]; exe=obj["executors"]; helper=obj["helpers"]
    req(type(inv) is dict and type(guard) is dict and type(exe) is dict and type(helper) is dict
        and set(guard)=={n for n in inv if n.startswith("guarded/")} and len(guard)==72
        and set(exe)==GUARDED_EXECUTORS and set(helper)==MEASURED_HELPER_FILES,
        "catalog-review-inventory-shape")
    for all_hashes in (guard,exe,helper):
        req(all(isinstance(v,str) and HEX.fullmatch(v) and inv.get(k,{}).get("sha256")==v
                for k,v in all_hashes.items()),"catalog-review-member-divergent")
    previous=i.baseline["oldFiles"]
    req(all(previous.get(k,{}).get("sha")==v for k,v in (guard|exe).items()),
        "catalog-review-protected-byte-divergent")
    req(set(obj["labEvidence"])==REQUIRED_LAB and all(isinstance(h,str) and HEX.fullmatch(h)
            for h in obj["labEvidence"].values()),"catalog-review-lab-evidence-missing")
    m=inv.get("snapshot-review-kit-manifest.json",{})
    req(m.get("sha256")==sha(i.man) and m.get("mode")==0o600,"catalog-review-manifest-member-divergent")

def postcheck(i, expected):
    # Run only under the supervisor's existing official window/recovery locks.
    obj, fingerprint=_review_files(i.p.state)
    req(fingerprint==expected,"catalog-review-replaced-during-activation")
    _shape(obj,i)
    i.base_verify()
    req(i.target()==i.next and i.p.current.resolve(strict=True)==i.new,
        "catalog-review-other-generation")
    i.verify_tree(i.new,True)
    req(_inventory(i.new)==obj["inventory"],"catalog-review-installed-inventory-divergent")
    req(sha(get(i.p.launcher,0o755))==obj["launcherSha256"],"catalog-review-launcher-divergent")
    # Absent proof must be explicitly denied. This is a read-only live entry
    # check, not proof issuance, archival, or production receipt validation.
    name="install-review-"+secrets.token_hex(16)
    probe=subprocess.run([str(i.p.launcher),"--snapshot-status",name],
        stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
        timeout=12,check=False,env={"PATH":"/usr/bin:/bin","PYTHONDONTWRITEBYTECODE":"1"})
    req(probe.returncode==2 and not probe.stdout and
        probe.stderr.strip()==b"backup_admin_blocked snapshot_receipt_invalid",
        "catalog-review-helper-output-divergent")
    i.base_verify()
    req(_inventory(i.new)==obj["inventory"] and _review_files(i.p.state)[1]==expected,
        "catalog-review-changed-before-commit")
    return {"guard":True,"helper":True,"manifest":True}

def activate(i, *, checkpoint=lambda name:None):
    # Missing or wrong-generation reviews must fail before any publication.
    obj, fingerprint=_review_files(i.p.state)
    _shape(obj,i)
    i.publish(checkpoint)
    return i.finish_activation(lambda:postcheck(i,fingerprint))
