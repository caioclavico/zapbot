"""Isolated candidate only: the first-origin fence must not be a deploy fallback."""
import array
import fcntl
import hashlib
import json
import os
import re
import stat
from contextlib import ExitStack

IMMUTABLE=0x10
_WORD=array.array("l",[0]).itemsize
GET=(2<<30)|(_WORD<<16)|(ord("f")<<8)|1
SET=(1<<30)|(_WORD<<16)|(ord("f")<<8)|2
FILE=os.O_RDONLY|os.O_CLOEXEC|os.O_NOFOLLOW|os.O_NONBLOCK
NAME="control.json"
LEASE=NAME+".publication-inflight"

class FenceError(ValueError):pass
def need(ok,code):
    if not ok:raise FenceError(code)
def flags(fd, new=None):
    d=array.array("l",[0 if new is None else new])
    fcntl.ioctl(fd,GET if new is None else SET,d,True)
    return d[0]
def identity(fd):
    s=os.fstat(fd);return s.st_dev,s.st_ino
def check_file(fd,uid):
    s=os.fstat(fd)
    need(stat.S_ISREG(s.st_mode) and s.st_uid==uid and s.st_nlink==1 and
         stat.S_IMODE(s.st_mode)==0o600 and 1<=s.st_size<=4096,"legacy-control-metadata-drift")
    raw=os.pread(fd,4097,0)
    d=json.loads(raw)
    need(d.get("version")==1 and d.get("state")=="suspended","legacy-control-not-suspended")
    return hashlib.sha256(raw).hexdigest()
def absent(dirfd,name):
    try:os.stat(name,dir_fd=dirfd,follow_symlinks=False)
    except FileNotFoundError:return True
    return False

def arm_fixture(*,host_path,reader_alias,guard,transaction,after_armed):
    # This entry is fixture-only and never points into the installed kit or Docker Router.
    need(os.geteuid()==0 and re.fullmatch(r"[a-f0-9]{48}",transaction) is not None,"legacy-fence-invalid-fixture")
    need(all(x.is_absolute() and x.resolve(strict=True)==x and x.parts[1]=="tmp" for x in (host_path,reader_alias,guard)),
         "legacy-fence-outside-fixture")
    with ExitStack() as stack:
        def opn(path,open_flags,**kw):
            fd=os.open(path,open_flags,**kw);stack.callback(os.close,fd);return fd
        g=opn(guard,FILE|os.O_DIRECTORY)
        gs=os.fstat(g)
        need(gs.st_uid==0 and stat.S_IMODE(gs.st_mode)==0o700 and
             identity(g) not in {identity(opn(x,FILE|os.O_DIRECTORY)) for x in (host_path,reader_alias)},"legacy-fence-guard-drift")
        lk=opn("announcer-resume.lock",FILE,dir_fd=g)
        ls=os.fstat(lk)
        need(stat.S_ISREG(ls.st_mode) and ls.st_uid==0 and ls.st_nlink==1 and
             stat.S_IMODE(ls.st_mode)==0o600,"legacy-fence-lock-drift")
        fcntl.flock(lk,fcntl.LOCK_EX|fcntl.LOCK_NB)
        need(absent(g,"recovery-pending"),"legacy-fence-recovery-pending")
        d=opn(host_path,FILE|os.O_DIRECTORY);a=opn(reader_alias,FILE|os.O_DIRECTORY)
        ds=os.fstat(d)
        need(identity(d)==identity(a) and ds.st_uid==1000 and stat.S_IMODE(ds.st_mode)==0o700,
             "legacy-fence-alias-drift")
        c=opn(NAME,FILE,dir_fd=d);ca=opn(NAME,FILE,dir_fd=a)
        need(identity(c)==identity(ca) and absent(d,LEASE),"legacy-fence-active-or-divergent")
        original=check_file(c,1000)
        df,cf=flags(d),flags(c)
        need(not (df|cf)&IMMUTABLE,"legacy-fence-existing-flags")
        doc={"phase":"fence-installing","transaction":transaction,"directory":identity(d),"file":identity(c),
             "originalDirectoryFlags":df,"originalFileFlags":cf,"controlSha256":original}
        marker=opn("recovery-pending",os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_CLOEXEC,mode=0o600,dir_fd=g)
        with os.fdopen(os.dup(marker),"wb") as out:
            out.write(json.dumps(doc,sort_keys=True,separators=(",",":")).encode("ascii"));out.flush();os.fsync(out.fileno())
        os.fsync(g)
        flags(d,df|IMMUTABLE)
        flags(c,cf|IMMUTABLE)
        os.fsync(c);os.fsync(d)
        new=opn(NAME,FILE,dir_fd=d)
        need(identity(new)==identity(c) and identity(c)==identity(ca) and
             flags(d)&IMMUTABLE and flags(c)&IMMUTABLE and flags(a)&IMMUTABLE and flags(ca)&IMMUTABLE and
             check_file(new,1000)==original and absent(d,LEASE),"legacy-fence-postcheck-failed")
        # Used only as CI notification. No Docker or production mutation is called here.
        after_armed()
