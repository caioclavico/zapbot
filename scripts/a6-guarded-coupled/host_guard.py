"""Root-owned guard contract. This review entry observes only, never stages, installs or deploys."""
import os
import stat
from pathlib import Path

RUNTIME_GUARD = Path("/run/odisseu-announcer-guard")
HOST_GUARD = Path("/var/lib/odisseu-a6/announcer-guard")
LOCK = "announcer-resume.lock"
MARKER = "recovery-pending"
READY = "ready"

def require(ok, reason):
    if not ok:
        raise ValueError(reason)

def inode(path, *, directory=False):
    s = Path(path).lstat()
    require(s.st_uid == 0 and not s.st_mode & 0o022 
            and (stat.S_ISDIR(s.st_mode) if directory else stat.S_ISREG(s.st_mode) and s.st_nlink == 1),
            "guard-object-untrusted")
    return (s.st_dev,s.st_ino)

def compare(*, runner_roots, host_guard=HOST_GUARD):
    require(host_guard.is_absolute() and host_guard.resolve(strict=True)==host_guard,"host-guard-noncanonical")
    root_id=inode(host_guard,directory=True)
    host_ids={key:inode(host_guard/key) for key in (LOCK,MARKER,READY)}
    require(len(set(host_ids.values()))==3,"guard-identity-alias")
    for role, root in runner_roots.items():
        p=root/RUNTIME_GUARD.relative_to("/")
        require(p.resolve(strict=True)==p and inode(p,directory=True)==root_id, "guard-directory-mismatch:"+role)
        for key,expected in host_ids.items():
            require(inode(p/key)==expected, "guard-inode-mismatch:"+role+":"+key)
    return {"root":root_id,"objects":host_ids,"roles":list(runner_roots),"mode":"check-only"}
