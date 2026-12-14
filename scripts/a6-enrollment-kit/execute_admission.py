"""A6 reader-maintenance admission and replay-safe orchestration.

The verifier accepts an operator public key which must be enrolled independently.
This module does not create keys/signatures, renew grants, or pick an engine.
"""
import fcntl
import hashlib
import json
import os
import re
import stat
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

from entry_guarded import validate_identities, unique
from profile_check import PINS, RELEASE

DOMAIN=b"odisseu/a6/guarded-reader-execute/v2\n"
ACTION="replace-node-reader-only"
SECONDS=120
MAX=8192
HEX64=r"[0-9a-f]{64}"
TX=r"[0-9a-f]{48}"
KEY=Path("/etc/odisseu-a6/node-only-operator-ed25519.der")
SPKI_ED25519=bytes.fromhex("302a300506032b6570032100")

def need(ok,reason):
    if not ok:raise ValueError(reason)

def canonical(doc):
    return json.dumps(doc,sort_keys=True,separators=(",",":"),ensure_ascii=True,allow_nan=False).encode()

def binding_digest():
    return hashlib.sha256(canonical(PINS)).hexdigest()

def verify_ed25519(public_der, msg, sig):
    if (type(public_der) is not bytes or len(public_der)!=44 or not public_der.startswith(SPKI_ED25519)
        or type(msg) is not bytes or not 0<len(msg)<=MAX+len(DOMAIN) or type(sig) is not bytes or len(sig)!=64):
        return False
    try:
        with tempfile.TemporaryDirectory(prefix="a6-public-verify-") as tmp:
            root=Path(tmp)
            for name,data in (("key.der",public_der),("msg",msg),("sig",sig)):
                (root/name).write_bytes(data)
            res=subprocess.run(["/usr/bin/openssl","pkeyutl","-verify","-pubin","-keyform","DER","-rawin",
                "-inkey",str(root/"key.der"),"-in",str(root/"msg"),"-sigfile",str(root/"sig")],
                stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=5,check=False)
            return res.returncode==0
    except (OSError,subprocess.SubprocessError):return False

def operator_verify(msg,sig):
    from entry_guarded import strict_file
    need(os.geteuid()==0,"admission-root-required")
    with strict_file(KEY,44) as f:
        need(stat.S_IMODE(os.fstat(f.fileno()).st_mode)==0o444,"operator-public-key-untrusted")
        key=f.read(45)
    return verify_ed25519(key,msg,sig)

def validate(raw,sig,clock,verify):
    need(type(raw) is bytes and 0<len(raw)<=MAX and type(sig) is bytes and len(sig)==64,
         "authorization-absent-or-invalid")
    d=json.loads(raw,object_pairs_hook=unique)
    fields={"action","transaction","releaseSha","profileSha256","identities","runtimeReceiptSha256","issuedAt","expiresAt"}
    need(type(d) is dict and d.keys()==fields and raw==canonical(d),"authorization-schema-invalid")
    need(d["action"]==ACTION and d["releaseSha"]==RELEASE and d["profileSha256"]==binding_digest(),
         "authorization-profile-mismatch")
    need(type(d["transaction"]) is str and re.fullmatch(TX,d["transaction"]) is not None,
         "authorization-transaction-invalid")
    need(type(d["runtimeReceiptSha256"]) is str and re.fullmatch(HEX64,d["runtimeReceiptSha256"]) is not None,
         "authorization-runtime-receipt-invalid")
    validate_identities(d["identities"])
    now=clock()
    i,e=d["issuedAt"],d["expiresAt"]
    need(all(type(x) is int for x in (i,e,now)) and 0 < e-i <= SECONDS and i<=now<e,
         "authorization-expired-or-clock-invalid")
    need(verify(DOMAIN+raw,sig) is True,"authorization-signature-invalid")
    return d

def syncdir(p):
    d=os.open(p,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:os.fsync(d)
    finally:os.close(d)

class Journal:
    def __init__(self,root):
        self.root=Path(root)
        s=self.root.lstat()
        need(self.root.is_absolute() and self.root==self.root.resolve(strict=True) and stat.S_ISDIR(s.st_mode)
             and s.st_uid==os.geteuid() and stat.S_IMODE(s.st_mode)==0o700,"execution-journal-untrusted")

    def path(self,tx,event):
        need(type(tx) is str and re.fullmatch(TX,tx) and event in ("attempt","outcome"),"execution-journal-name-invalid")
        return self.root/(tx+"."+event+".json")

    def get(self,tx,event):
        p=self.path(tx,event)
        try: fd=os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        except FileNotFoundError:return None
        with os.fdopen(fd,"rb") as f:
            s=os.fstat(f.fileno())
            need(stat.S_ISREG(s.st_mode) and s.st_uid==os.geteuid() and s.st_nlink==1
                 and stat.S_IMODE(s.st_mode)==0o600 and 0<s.st_size<=MAX,"execution-journal-untrusted")
            return json.loads(f.read(MAX+1),object_pairs_hook=unique)

    def write(self,tx,event,record):
        p=self.path(tx,event)
        fd=os.open(p,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,"wb") as f:
            f.write(canonical(record));f.flush();os.fsync(f.fileno())
        syncdir(self.root)

    def _resolved(self,tx,a):
        out=self.get(tx,"outcome")
        if a and type(out) is dict and set(out)=={"state","requestSha256"} and out["requestSha256"]==a.get("requestSha256"):
            if out["state"] in ("completed","rolled-back"): return out["state"]
        return None

    def unresolved(self):
        # Include malformed/partial attempts as untrusted rather than skipping them.
        for p in self.root.glob("*.attempt.json"):
            tx=p.name.removesuffix(".attempt.json")
            a=self.get(tx,"attempt")
            if self._resolved(tx,a) is None:
                return True
        return False

    def status(self,tx):
        a=self.get(tx,"attempt")
        if a is None:return "unknown"
        return self._resolved(tx,a) or "recovery-pending"

def execute(raw,sig,*,clock,verify,backend,journal):
    """One attempt. Never retry, roll back, or clear pending after an uncertain mutation."""
    doc=validate(raw,sig,clock,verify)
    tx=doc["transaction"]
    need(journal.get(tx,"attempt") is None,"authorization-reused")
    need(not journal.unresolved(),"execution-recovery-pending")
    with backend.lock() as held:
        need(held() is True,"execution-lock-lost")
        need(journal.get(tx,"attempt") is None,"authorization-reused")
        need(not journal.unresolved() and backend.pending() is False,"execution-recovery-pending")
        rec=backend.read_runtime_receipt()
        need(type(rec) is dict and rec.get("hold") is True and rec.get("announcer")=="suspended"
             and rec.get("sharedGuard") is True and rec.get("legacyRollbackStarts") is False
             and hashlib.sha256(canonical(rec)).hexdigest()==doc["runtimeReceiptSha256"],
             "runtime-receipt-mismatch")
        need(backend.verify_bound_archives(doc["identities"]) is True,"execution-artifact-unverified")
        # Binding and expiry are checked again under the lock.
        validate(raw,sig,clock,verify)
        need(held() is True,"execution-lock-lost")
        h=hashlib.sha256(DOMAIN+raw+sig).hexdigest()
        journal.write(tx,"attempt",{"requestSha256":h})
        # A persistent pending marker must be durable BEFORE dispatch; backend
        # must not attempt work if this step fails. Any failure retains the attempt.
        backend.mark_pending(tx,h)
        need(held() is True and backend.pending() is True,"execution-pending-not-durable")
        validate(raw,sig,clock,verify)
        need(held() is True,"execution-lock-lost")
        # The allowlisted engine runs one restricted Node-reader operation only.
        outcome=backend.invoke_once(doc,held)
        need(held() is True,"execution-recovery-pending")
        if outcome=={"transaction":tx,"readerImage":PINS["scope-reader"]["digest"],"mode":"verified"}:
            state="completed"
        elif outcome=={"transaction":tx,"rollbackImage":PINS["rollback-variant"]["digest"],"mode":"verified-rollback"}:
            state="rolled-back"
        else: raise ValueError("execution-recovery-pending")
        journal.write(tx,"outcome",{"state":state,"requestSha256":h})
        return {"state":state,"transaction":tx,"automaticRetry":False,
                "requiresGuardReconciliation":True}
