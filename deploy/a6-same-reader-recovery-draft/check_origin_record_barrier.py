"""Read-only origin barrier. Never returns payload bytes or record identifiers."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat

MEMBER="guarded/reconciliation-binding.json"
TX=re.compile(r"[0-9a-f]{48}\Z")
HASH=re.compile(r"[0-9a-f]{64}\Z")

def read_root_private(path, ceiling):
    fd=os.open(path,os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW|os.O_CLOEXEC)
    with os.fdopen(fd,"rb") as r:
        s=os.fstat(r.fileno())
        if (not stat.S_ISREG(s.st_mode) or s.st_uid!=0 or s.st_nlink!=1 or
            stat.S_IMODE(s.st_mode)!=0o600 or not 0<s.st_size<=ceiling):
            raise ValueError("origin-record-untrusted")
        raw=r.read(ceiling+1)
        if len(raw)!=s.st_size:
            raise ValueError("origin-record-drift")
        return raw

def probe(generation, catalog, journal):
    raw=read_root_private(generation/MEMBER,262144)
    obj=json.loads(raw)
    tx,rq=obj.get("transaction"),obj.get("requestSha256")
    if not (isinstance(tx,str) and TX.fullmatch(tx) and isinstance(rq,str) and HASH.fullmatch(rq)):
        raise ValueError("origin-record-binding-unproved")
    matched_catalog=hashlib.sha256(raw).hexdigest()==catalog["guarded"][MEMBER]
    if not matched_catalog:
        raise ValueError("origin-record-catalog-drift")
    real_attempt=json.loads(read_root_private(journal/(tx+".attempt.json"),32768))
    matches=real_attempt.get("requestSha256")==rq
    if not matches:
        raise ValueError("origin-record-production-association-unproved")
    return {"component":MEMBER,"sealed":True,"mode":"0600",
            "live_journal_binding":True,"laboratory_export":"refused"}

def main():
    # No input path, no raw content, and no export capability.
    if os.geteuid()!=0:
        raise ValueError("origin-record-probe-root-required")
    p=Path("/usr/local/lib/odisseu-a6/current").resolve(strict=True)
    if p.parent!=Path("/usr/local/lib/odisseu-a6/releases"):
        raise ValueError("origin-record-generation-untrusted")
    c=json.loads(read_root_private(Path("/var/lib/odisseu-a6/window-iam-order-v6/catalog-review.json"),262144))
    result=probe(p,c,Path("/var/lib/odisseu-a6/first-origin-journal"))
    if Path("/usr/local/lib/odisseu-a6/current").resolve(strict=True)!=p:
        raise ValueError("origin-record-generation-drift")
    print(json.dumps(result,sort_keys=True))
    return 2

if __name__=="__main__":
    raise SystemExit(main())
