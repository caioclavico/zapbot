"""Register exactly the validated, static scope opener, never start or enable."""
import ctypes
import hashlib
import os
from pathlib import Path
import stat
import subprocess
import tempfile

UNIT="odisseu-a6-scope-opener.service"
MEMBER="guarded/"+UNIT
PIN="0d2093ff7fd39a0ee266799c54b4c65cda47902ba2f8e3cf51551711194993d0"
FRAGMENT="/etc/systemd/system/"+UNIT
PROPS=("LoadState","ActiveState","SubState","MainPID","UnitFileState","FragmentPath","DropInPaths")

def need(ok,reason):
    if not ok:raise ValueError(reason)

def payload(files):
    data=files.get(MEMBER,b"")
    need(hashlib.sha256(data).hexdigest()==PIN,"opener-exact-unit-required")
    return data

def unit_path(root):
    p=root/FRAGMENT.lstrip("/")
    for d in (p.parent,*p.parent.parents):
        s=d.lstat()
        need(stat.S_ISDIR(s.st_mode) and s.st_uid==os.geteuid() and not s.st_mode&0o022,
             "opener-parent-untrusted")
        if d==root: break
    return p

def existing(root,data):
    p=unit_path(root)
    try:s=p.lstat()
    except FileNotFoundError:return False
    need(stat.S_ISREG(s.st_mode) and s.st_nlink==1 and
         (s.st_uid,s.st_gid)==(os.geteuid(),os.getegid()) and stat.S_IMODE(s.st_mode)==0o644
         and p.read_bytes()==data,"opener-existing-unit-divergent")
    return True

def _sync(path):
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:os.fsync(fd)
    finally:os.close(fd)

def register(root,data):
    need(not existing(root,data),"opener-already-registered")
    p=unit_path(root)
    fd,tmp=tempfile.mkstemp(dir=p.parent,prefix=".a6-opener-")
    try:
        with os.fdopen(fd,"wb") as f:
            os.fchmod(f.fileno(),0o644);f.write(data);f.flush();os.fsync(f.fileno())
        rename=ctypes.CDLL(None,use_errno=True).renameat2
        rename.argtypes=(ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint)
        rename.restype=ctypes.c_int
        if rename(-100,os.fsencode(tmp),-100,os.fsencode(p),1):
            raise OSError(ctypes.get_errno(),"opener-registration-no-replace-failed")
        _sync(p.parent)
        need(existing(root,data),"opener-registration-not-observed")
    finally:
        try:os.unlink(tmp)
        except FileNotFoundError:pass

def unregister(root,data):
    if existing(root,data):
        p=unit_path(root)
        p.unlink();_sync(p.parent)

def _ctl(args):
    # These are the only verbs exposed by this helper.
    need(args==["daemon-reload"] or args==["show","--no-pager",*("--property="+p for p in PROPS),UNIT],
         "opener-manager-verb-refused")
    r=subprocess.run(["/usr/bin/systemctl",*args],cwd="/",env={"PATH":"/usr/bin:/bin","LANG":"C"},
                     capture_output=True,encoding="utf-8",timeout=20,check=False)
    need(r.returncode==0 and len(r.stdout)<4096,"opener-manager-indeterminate")
    return r.stdout

def observe(expected):
    lines=_ctl(["show","--no-pager",*("--property="+p for p in PROPS),UNIT]).splitlines()
    fields=dict(line.split("=",1) for line in lines)
    # No start or stop; if someone else started it we report and do not delete it.
    need(len(lines)==len(fields)==len(PROPS) and set(fields)==set(PROPS) and
         fields["ActiveState"]=="inactive" and fields["SubState"]=="dead" and fields["MainPID"] in ("","0")
         and not fields["DropInPaths"],"opener-manager-not-inert")
    if expected:
        need(fields["LoadState"]=="loaded" and fields["FragmentPath"]==FRAGMENT and
             fields["UnitFileState"]=="static","opener-manager-registration-divergent")
    else:
        need(fields["LoadState"]=="not-found" and not fields["FragmentPath"],"opener-manager-unexpected-unit")
    return fields

def reload_and_confirm(expected):
    _ctl(["daemon-reload"])
    return observe(expected)

def inactive_before_reversal():
    # A pending operation may have written the static file before the reload.
    # Its manager view may be absent or already registered; active is forbidden.
    try:return observe(True)
    except ValueError:return observe(False)
