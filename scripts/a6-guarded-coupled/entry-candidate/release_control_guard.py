"""Control-file I/O below the exact A6 persistent mount (candidate)."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
from contextlib import contextmanager

CONTROL = "/app/data/validated-release/control.json"
CONTROL_ENV = "RELEASE_ANNOUNCEMENT_CONTROL_PATH="
FILENAME = "control.json"
LEASE = FILENAME+".publication-inflight"

def require(condition, code):
    if not condition:
        raise ValueError(code)

def unique(pairs):
    obj={}
    for k,v in pairs:
        require(k not in obj,"reader-control-invalid")
        obj[k]=v
    return obj

@contextmanager
def control_dir(persistent_mount, uid):
    root=Path(persistent_mount)
    require(root.is_absolute() and root.resolve(strict=True)==root,"reader-control-path-invalid")
    flags=os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW
    base=os.open(root,flags)
    try:
        fd=os.open("validated-release",flags,dir_fd=base)
        try:
            def unchanged():
                s=os.fstat(fd)
                visible=os.stat("validated-release",dir_fd=base,follow_symlinks=False)
                m=os.fstat(base); current=root.lstat()
                require((s.st_dev,s.st_ino,m.st_dev,m.st_ino)==
                        (visible.st_dev,visible.st_ino,current.st_dev,current.st_ino)
                        and stat.S_ISDIR(visible.st_mode) and s.st_uid==uid and
                        not s.st_mode&0o022,"reader-control-directory-untrusted")
            unchanged()
            yield fd,unchanged
            unchanged()
        finally:
            os.close(fd)
    finally:
        os.close(base)

def read_control(fd,uid):
    flags=os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK
    with os.fdopen(os.open(FILENAME,flags,dir_fd=fd),"rb") as stream:
        s=os.fstat(stream.fileno())
        require(stat.S_ISREG(s.st_mode) and s.st_uid==uid and s.st_nlink==1
                and stat.S_IMODE(s.st_mode)==0o600 and 0<s.st_size<=4096,"reader-control-untrusted")
        raw=stream.read(4097)
    current=os.stat(FILENAME,dir_fd=fd,follow_symlinks=False)
    require(len(raw)==s.st_size and all(getattr(s,k)==getattr(current,k) for k in
            ("st_ino","st_dev","st_mode","st_uid","st_nlink","st_size","st_mtime_ns","st_ctime_ns")),
            "reader-control-changed")
    value=json.loads(raw,object_pairs_hook=unique)
    require(type(value) is dict and set(value)=={"version","state","updatedAt","reason"}
            and type(value["version"]) is int and value["version"]==1
            and value["state"] in ("open","suspended")
            and type(value["updatedAt"]) is str and len(value["updatedAt"])<=64
            and type(value["reason"]) is str and
            re.fullmatch(r"[a-zA-Z0-9._-]{1,60}",value["reason"]),"reader-control-invalid")
    return value,hashlib.sha256(raw).hexdigest()

def no_inflight(fd):
    try:
        os.stat(LEASE,dir_fd=fd,follow_symlinks=False)
    except FileNotFoundError:
        return
    raise ValueError("reader-announcer-inflight")

def suspended_control(persistent_mount,environment,runtime_uid):
    paths=[v for v in environment if v.startswith(CONTROL_ENV)]
    require(paths==[CONTROL_ENV+CONTROL],"reader-control-path-invalid")
    with control_dir(persistent_mount,runtime_uid) as (fd,check_dir):
        value,observed=read_control(fd,runtime_uid)
        require(value["state"]=="suspended","reader-announcer-not-suspended")
        no_inflight(fd)
        require(read_control(fd,runtime_uid)[1]==observed,"reader-control-changed")
        check_dir()
        return observed

@contextmanager
def exclusive_existing_lock(path, *, owner):
    path=Path(path)
    require(path.is_absolute() and path.resolve(strict=True)==path,"reader-lock-path-invalid")
    parent=path.parent.lstat()
    require(stat.S_ISDIR(parent.st_mode) and parent.st_uid==owner and
            not parent.st_mode & 0o022,"reader-lock-parent-invalid")
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    try:
        s=os.fstat(fd)
        require(stat.S_ISREG(s.st_mode) and s.st_uid==owner and s.st_nlink==1
                and not s.st_mode & 0o022,"reader-lock-file-invalid")
        try:
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("reader-announcer-maintenance-active") from exc
        def held():
            try:
                p=path.lstat(); d=path.parent.lstat()
                return (p.st_dev,p.st_ino,d.st_dev,d.st_ino)==(s.st_dev,s.st_ino,parent.st_dev,parent.st_ino)
            except OSError:
                return False
        require(held(),"reader-lock-replaced")
        yield held
    finally:
        os.close(fd)

