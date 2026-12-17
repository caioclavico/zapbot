"""Exact test broker directory and mount contract; no host mutation."""
import os
from pathlib import Path
import stat

ROOT = Path("/run/odisseu-test-handoff")
HANDOFF = ROOT / "handoff.sock"


def validate_directory(fd, *, path=ROOT):
    """Bind name only through this already-open, root-managed directory."""
    st=os.fstat(fd)
    named=path.lstat()
    if not (path.resolve(strict=True)==path and
            (named.st_dev,named.st_ino)==(st.st_dev,st.st_ino) and stat.S_ISDIR(st.st_mode) and
            (st.st_uid,st.st_gid,stat.S_IMODE(st.st_mode))==(0,1000,0o750)):
        raise RuntimeError("test-broker-root-directory-divergent")
    return st


def validate_handoff_mount(mounts):
    exact={"Type":"bind","Source":str(ROOT),"Destination":str(ROOT),
           "Mode":"ro","RW":False,"Propagation":"rprivate"}
    candidates=[m for m in mounts if m.get("Source")==str(ROOT) or m.get("Destination")==str(ROOT)]
    if (len(candidates)!=1 or candidates[0].get("Mode","") not in {"","ro"} or
        {k:v for k,v in candidates[0].items() if k!="Mode"}!={k:v for k,v in exact.items() if k!="Mode"}):
        raise RuntimeError("test-broker-read-only-mount-divergent")
    for mount in mounts:
        dest=Path(mount["Destination"])
        if dest!=ROOT and (dest in ROOT.parents or ROOT in dest.parents):
            raise RuntimeError("test-broker-overlay-divergent")
