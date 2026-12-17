"""This reviewed file is installed as runtime/dispatch.py in one test generation.

It executes exclusively under the signed systemd unit. It has no production
route, command arguments, raw Docker API bridge, or operator-script fallback.
"""
import hashlib
import json
import os
import stat
import sys
from pathlib import Path

RELEASES=Path("/usr/local/lib/odisseu-a6-test-origin/releases")
PACKAGE=Path("/usr/local/lib/odisseu-a6-test-origin-supervisor")
ROOT=Path("/var/lib/odisseu-a6-test-origin")
UNIT=Path("/etc/systemd/system/odisseu-a6-test-same-node-dispatcher.service")

def require(value,error):
    if not value: raise ValueError(error)

def private(path,mode=0o600,limit=2*1024*1024):
    fd=os.open(path,os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW)
    with os.fdopen(fd,"rb") as f:
        st=os.fstat(f.fileno())
        require(stat.S_ISREG(st.st_mode) and st.st_uid==0 and st.st_nlink==1 and
                stat.S_IMODE(st.st_mode)==mode and 0<st.st_size<=limit,"test-dispatch-entry-private-input")
        raw=f.read(limit+1)
        require(len(raw)==st.st_size,"test-dispatch-entry-private-drift")
        return raw

def sha(raw):
    return hashlib.sha256(raw).hexdigest()

def launch():
    entry=Path(__file__).absolute()
    gen=entry.parents[1]
    current=ROOT/"genesis"/"current"
    # The successor dispatcher admits only the real root systemd host and a
    # root-owned active generation pointer, in addition to the base gates.
    require(os.getegid()==0 and Path("/proc/1/comm").read_text().strip()=="systemd" and
            current.is_symlink() and current.lstat().st_uid==current.lstat().st_gid==0,
            "test-dispatch-successor-not-root-systemd")
    require(os.geteuid()==0 and not sys.argv[1:] and sys.flags.isolated==1 and
            entry.resolve(strict=True)==entry and entry.parent.name=="runtime" and entry.name=="dispatch.py" and
            gen.parent==RELEASES and current.is_symlink() and current.resolve(strict=True)==gen and
            not os.path.lexists("/usr/local/lib/odisseu-a6"),"test-dispatch-entry-not-current-test-generation")
    manifest=json.loads(private(gen/"generation-manifest.json"))
    review=manifest["dispatcherContract"]
    require(manifest["generation"]==review["generation"]==gen.name and review["environment"]=="test" and
            review["entry"]=={"destination":str(entry),"mode":0o600,"sha256":sha(private(entry))} and
            review["unit"]=={"destination":str(UNIT),"mode":0o644,"sha256":sha(private(UNIT,0o644))} and
            PACKAGE.resolve(strict=True)==PACKAGE and all(p.lstat().st_uid==0 and not p.lstat().st_mode&0o022
                   for p in (PACKAGE,*PACKAGE.parents)),"test-dispatch-entry-manifest-drift")
    # The root-owned package must still match the signed private review. The
    # fixed installed package is intentionally not an environment override.
    sys.path.insert(0,str(PACKAGE))
    from protected_test_dispatch_service import serve
    serve(gen, review)

if __name__=="__main__":
    try:
        launch()
    except (ValueError,RuntimeError,KeyError,OSError):
        raise SystemExit("test-dispatch-entry-refused")
