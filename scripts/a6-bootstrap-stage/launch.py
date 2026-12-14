#!/usr/bin/python3 -I
"""Root-only fixed bootstrap, no execution aliases."""
import hashlib
import json
import os
from pathlib import Path
import stat
import sys

def require(ok):
    if not ok:raise SystemExit("bootstrap-launch-protected-entry-required")

base=Path("/var/lib/odisseu-a6/first-origin-bootstrap/tools")
live=Path("/usr/local/lib/odisseu-a6/current")
expected="5f6d9b109e4fbb7403a6115c12f8826e4a76d1724a66bba42c8274fadbc4d8a9"
require(os.geteuid()==0 and sys.argv[1:]==["--prepare-stopped-reader-and-rollback"] and
        Path(__file__).resolve(strict=True)==base/"launch.py" and live.resolve(strict=True)==live.parent/"releases"/expected)
def protected(p,directory=False):
    s=p.lstat()
    require(s.st_uid==0 and (not s.st_mode&0o022)
            and (stat.S_ISDIR(s.st_mode) if directory else stat.S_ISREG(s.st_mode) and s.st_nlink==1))
for parent in (base,*base.parents,base/"guarded",live.resolve()):
    protected(parent,True)
manifest=base/"TOOLS-MANIFEST.json"
protected(manifest)
document=json.loads(manifest.read_bytes())
installed={str(p.relative_to(base)) for where in (base,base/"guarded") for p in where.glob("*.py")}
require(set(document)==installed)
for name,digest in document.items():
    p=base/name
    protected(p)
    require(hashlib.sha256(p.read_bytes()).hexdigest()==digest)
sys.dont_write_bytecode=True
sys.path[:0]=[str(base),str(base/"guarded"),str(live.resolve())]
from bootstrap_host import main
print(json.dumps(main(),sort_keys=True))
