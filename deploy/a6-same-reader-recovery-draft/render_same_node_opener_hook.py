"""Render an isolated root hook only from complete, reviewed member hashes."""
import re
from dual_entry_catalog import MEMBERS, sha

PIN=re.compile(r"[0-9a-f]{64}\Z")

def render(*,manifest,files,unit_text,signed,verify):
    required=set(MEMBERS)|{"odisseu-a6-same-node-opener.service"}
    if (set(files)!=required or set(manifest)!=required or
        not all(type(b) is bytes and 0<len(b)<=262144 for b in files.values()) or
        {n:sha(b) for n,b in files.items()}!=manifest or
        files["odisseu-a6-same-node-opener.service"]!=unit_text or
        type(signed) is not bytes or len(signed)!=64 or verify(manifest,signed) is not True):
        raise ValueError("same-node-opener-hook-review-required")
    pins={n:h for n,h in sorted(manifest.items()) if n.endswith(".py")}
    if not all(PIN.fullmatch(h) for h in pins.values()):
        raise ValueError("same-node-opener-hook-member-pin")
    return ('''#!/usr/bin/python3 -I
import hashlib, os, re, stat, sys
from pathlib import Path
sys.dont_write_bytecode=True
if os.geteuid()!=0 or len(sys.argv)!=2 or sys.argv[1] not in ("birth","stop"):
    raise SystemExit(2)
root=Path("/usr/local/lib/odisseu-a6/current").resolve(strict=True)
if root.parent!=Path("/usr/local/lib/odisseu-a6/releases") or not re.fullmatch(r"[0-9a-f]{64}",root.name):
    raise SystemExit(2)
for n,d in '''+repr(pins)+'''.items():
    fd=os.open(root/n,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as f:
        st=os.fstat(f.fileno())
        if (not stat.S_ISREG(st.st_mode) or st.st_uid!=0 or st.st_gid!=0
                or st.st_nlink!=1 or stat.S_IMODE(st.st_mode)!=0o644
                or not 0<st.st_size<=262144 or hashlib.sha256(f.read(262145)).hexdigest()!=d):
            raise SystemExit(2)
sys.path[:0]=[str(root/"guarded"),str(root)]
from same_node_opener_lifecycle import cli
raise SystemExit(cli(root,sys.argv[1]))
''').encode()
