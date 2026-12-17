"""Candidate registrar: publishes one sealed generation review, never activates it."""
import ctypes, hashlib, json, os, re, stat, tempfile
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

HEX = re.compile(r"[a-f0-9]{64}\Z")
OP = re.compile(r"[a-f0-9]{32}\Z")
NAMES = frozenset({"kit.tar","pins.json","catalog-review.json","catalog-review.pin","permissions_host.py","catalog_post_activation.py"})
def sha(raw): return hashlib.sha256(raw).hexdigest()
def canonical(d): return (json.dumps(d,sort_keys=True,separators=(",",":"))+"\n").encode()
def demand(condition,code):
    if not condition: raise ValueError(code)

def fsync_dir(path):
    fd=os.open(path,os.O_DIRECTORY|os.O_NOFOLLOW|os.O_RDONLY)
    try: os.fsync(fd)
    finally: os.close(fd)

def _write(path,raw):
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,"wb") as f:
        f.write(raw);f.flush();os.fsync(f.fileno())

def rename_exclusive(src,dst):
    libc=ctypes.CDLL(None,use_errno=True)
    fn=getattr(libc,"renameat2",None)
    demand(fn is not None,"catalog-registration-exclusive-rename-unavailable")
    fn.argtypes=(ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint)
    if fn(-100,os.fsencode(src),-100,os.fsencode(dst),1)!=0:
        err=ctypes.get_errno()
        raise OSError(err,os.strerror(err),str(dst))

def register(destination, incoming, *, authorization, observed_operation, current_generation,
             guard_live, seal_archive, verify_review):
    """Use inside the official locked registration transaction only.

    Authorization must come from a trusted root-local release intent (never from
    the bundle being registered).  Callbacks are supplied by the official
    supervisor, not CLI arguments or untrusted package source.
    """
    destination=Path(destination); parent=destination.parent
    demand(os.geteuid()==0 and parent.resolve(strict=True)==parent and parent.stat().st_uid==0
           and not (stat.S_IMODE(parent.stat().st_mode)&0o022),"catalog-registration-parent-untrusted")
    demand(set(incoming)==NAMES and all(type(x) is bytes and x for x in incoming.values()),
           "catalog-registration-package-members")
    demand(set(authorization)=={"operation","expiresUtc","previous","manifestSha256","archiveSha256","reviewSha256"}
           and isinstance(authorization["operation"],str) and OP.fullmatch(authorization["operation"])
           and all(isinstance(authorization[k],str) and HEX.fullmatch(authorization[k])
                   for k in ("previous","manifestSha256","archiveSha256","reviewSha256")),
           "catalog-registration-authorization-invalid")
    expiry=datetime.fromisoformat(authorization["expiresUtc"].replace("Z","+00:00"))
    def live():
        demand(expiry.tzinfo is not None and datetime.now(timezone.utc)<expiry
               and observed_operation()==authorization["operation"],
               "catalog-registration-operation-expired-or-different")
        demand(current_generation()==authorization["previous"],"catalog-registration-previous-generation-drift")
        demand(guard_live() is True,"catalog-registration-guard-or-recovery-pending")
    live()
    demand(not os.path.lexists(destination),"catalog-registration-already-exists")
    pins=json.loads(incoming["pins.json"])
    demand(pins=={"archive":authorization["archiveSha256"],"manifest":authorization["manifestSha256"]}
           and sha(incoming["kit.tar"])==pins["archive"],"catalog-registration-archive-or-pin-divergent")
    manifest, files=seal_archive(incoming["kit.tar"],pins)
    demand(sha(manifest)==pins["manifest"],"catalog-registration-manifest-divergent")
    for n in ("permissions_host.py","catalog_post_activation.py"):
        demand(files[n]==incoming[n],"catalog-registration-supervisor-module-divergent")
    base=json.loads(files["sealed-baseline.json"])
    demand(base["old"]==authorization["previous"],"catalog-registration-package-base-divergent")
    raw=incoming["catalog-review.json"]
    demand(sha(raw)==authorization["reviewSha256"] and incoming["catalog-review.pin"]==sha(raw).encode()+b"\n",
           "catalog-registration-review-pin-divergent")
    review=json.loads(raw)
    demand(canonical(review)==raw,"catalog-registration-review-not-canonical")
    candidate=SimpleNamespace(next="releases/"+pins["manifest"],man=manifest,files=files,baseline=base)
    verify_review(review,candidate)
    demand(review["target"]==candidate.next,"catalog-registration-review-other-generation")
    with tempfile.TemporaryDirectory(prefix=".catalog-register-",dir=parent) as scratch:
        stage=Path(scratch)/"generation"; stage.mkdir(mode=0o700)
        for n,data in incoming.items():_write(stage/n,data)
        _write(stage/"registration.json",canonical({"operation":authorization["operation"],"previous":base["old"],
                "new":candidate.next,"expiresUtc":authorization["expiresUtc"],"manifest":pins["manifest"],
                "archive":pins["archive"],"review":sha(raw),"activated":False}))
        fsync_dir(stage)
        live()  # recheck the official lock, pending marker, and old generation before publication
        demand(not os.path.lexists(destination),"catalog-registration-already-exists")
        rename_exclusive(stage,destination)
        fsync_dir(parent)
    live()
    _write(destination/"registration-accepted",sha((destination/"registration.json").read_bytes()).encode()+b"\n")
    fsync_dir(destination)
    return {"registered":True,"generation":candidate.next,"activated":False}
