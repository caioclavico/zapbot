"""Restricted reader-maintenance backend. No Docker socket, subprocess or VM transport.

Only the isolated factory currently supplies an engine. The native transaction
sequence is the same for activation and recovery; the engine in the test is inert.
"""
import fcntl
import os
import stat
from contextlib import contextmanager
from pathlib import Path

from execute_admission import canonical, need, syncdir
from entry_guarded import validate_identities
from profile_check import PINS

HOST_GUARD="/var/lib/odisseu-a6/announcer-guard"
GUARD=(HOST_GUARD,"/run/odisseu-announcer-guard","ro")
SOCKET=("/run/odisseu-release-scope-reader-1a9b909","/run/odisseu-release-scope-reader","ro")
KEY=("/etc/odisseu-a6/release-scope-reader-1a9b909.key","/run/secrets/odisseu-release-scope-reader.key","ro")
ROLES=("candidate","active-replacement","rollback-variant","scope-reader")
INITIAL=("active-replacement","rollback-variant","legacy-retained")

def inode(path, expected_owner, directory=False):
    s=path.lstat()
    need(s.st_uid==expected_owner and not s.st_mode&0o022
         and (stat.S_ISDIR(s.st_mode) if directory else stat.S_ISREG(s.st_mode) and s.st_nlink==1),
         "native-guard-unsafe")
    return (s.st_dev,s.st_ino)

class NativeBackend:
    def __init__(self,*,engine,guard_dir,owner,archives,safety,base_mounts):
        self.engine=engine
        self.dir=Path(guard_dir)
        need(self.dir.resolve(strict=True)==self.dir and owner==os.geteuid(),"native-guard-path")
        need(self.dir!=Path(HOST_GUARD),"native-production-not-available")
        self.owner=owner
        self.archives=archives
        self.safety=safety
        self.base=tuple(base_mounts)
        need(self.base.count(GUARD)==1 and len({m[1] for m in self.base})==len(self.base)
             and not {SOCKET[1],KEY[1]}&{m[1] for m in self.base},"native-mount-plan-invalid")
        self.held=None
        self.token=None
        self.sealed=None
        self.legacy=None
        self.images=None

    @contextmanager
    def lock(self):
        need(self.held is None,"native-lock-busy")
        p=self.dir/"announcer-resume.lock"
        a=inode(self.dir,self.owner,True)
        d=inode(p,self.owner)
        fd=os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        try:
            s=os.fstat(fd)
            need((s.st_dev,s.st_ino)==d,"native-lock-drift")
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            ready=inode(self.dir/"ready",self.owner)
            def held():
                try:return self.held is held and inode(self.dir,self.owner,True)==a and inode(p,self.owner)==d and inode(self.dir/"ready",self.owner)==ready
                except (OSError,ValueError): return False
            self.held=held
            self.token=None
            self.sealed=None
            self.images=None
            self.legacy=None
            try:yield held
            finally:self.held=None
        finally:os.close(fd)

    def pending(self):
        return os.path.lexists(self.dir/"recovery-pending")

    def _safe(self, pending):
        need(self.held is not None and self.held() is True,"native-lock-lost")
        current=self.safety()
        need(current=={"hold":True,"announcer":"suspended","inflight":False},"native-control-not-safe")
        need(self.pending() is pending,"native-recovery-pending" if not pending else "native-marker-missing")
        if pending:
            p=self.dir/"recovery-pending"
            need(self.token is not None and inode(p,self.owner)==self.token,"native-marker-drift")
        legacy=self.engine.inspect("legacy-retained")
        need(legacy["running"] is False and (self.legacy is None or legacy==self.legacy),"native-legacy-container-changed")

    def _assert_identity(self,role,row,mounts,running):
        img=self.engine.image(role)
        need(self.images is None or self.images[role]==img,"native-image-catalog-drift")
        need(img["manifest"]==PINS[role]["digest"] and row["image"]==img["id"]
             and row["manifest"]==img["manifest"] and row["uid"]=="1000:1000"
             and row["running"] is running and row["autoRemove"] is False,
             "native-runtime-identity-mismatch")
        need(tuple(map(tuple,row["mounts"]))==mounts,"native-runtime-mount-mismatch")
        need(row["guard"]==[list(inode(self.dir/"announcer-resume.lock",self.owner)),
                            list(inode(self.dir/"ready",self.owner))],"native-runtime-guard-mismatch")

    def _slot(self,role,mounts,running):
        row=self.engine.inspect(role)
        self._assert_identity(role,row,mounts,running)
        if self.sealed is not None and role in self.sealed:
            need(row["id"]==self.sealed[role],"native-container-drift")
        return row

    def read_runtime_receipt(self):
        self._safe(False)
        self.legacy=self.engine.inspect("legacy-retained")
        old=self._slot("active-replacement",self.base,True)
        rb=self._slot("rollback-variant",self.base,False)
        need(old["id"]!=rb["id"] and self.engine.inspect("scope-reader") is None,
             "native-unexpected-stage")
        images={r:self.engine.image(r) for r in ROLES}
        need(all(images[r]["manifest"]==PINS[r]["digest"] and images[r]["user"]=="1000:1000"
                 for r in ROLES) and len({v["id"] for v in images.values()})==len(ROLES),
             "native-manifest-role-mismatch")
        self.images=images
        self.sealed={"active-replacement":old["id"],"rollback-variant":rb["id"]}
        return {"hold":True,"announcer":"suspended","sharedGuard":True,"legacyRollbackStarts":False,
                "sourceIds":dict(self.sealed),"legacyId":self.legacy["id"],
                "imageBindings":images,"plannedMounts":[list(m) for m in self.base+(SOCKET,KEY)],
                "guard":old["guard"]}

    def verify_bound_archives(self, identities):
        validate_identities(identities)
        self._safe(False)
        return self.archives(identities) is True

    def mark_pending(self,tx,h):
        self._safe(False)
        f=self.dir/"recovery-pending"
        fd=os.open(f,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,"wb") as stream:
            stream.write(canonical({"transaction":tx,"requestSha256":h}));stream.flush();os.fsync(stream.fileno())
        syncdir(self.dir)
        self.token=inode(f,self.owner)

    def _mutate(self,fn,*args):
        self._safe(True)
        out=fn(*args)
        self._safe(True)
        return out

    def invoke_once(self, doc, held):
        need(held is self.held and self.sealed is not None,"native-receipt-not-sealed")
        self._safe(True)
        live=self._slot("active-replacement",self.base,True)
        back=self._slot("rollback-variant",self.base,False)
        mounts=self.base+(SOCKET,KEY)
        need(all(self.images[r]==self.engine.image(r) for r in ROLES),"native-image-catalog-drift")
        expected_id=self.images["scope-reader"]["id"]
        new=self._mutate(self.engine.stage_reader,doc["transaction"],expected_id,
                         PINS["scope-reader"]["digest"],live["id"],mounts)
        need(new!=live["id"] and new!=back["id"] and new!=self.legacy["id"],"native-node-alias")
        self.sealed["scope-reader"]=new
        self._slot("scope-reader",mounts,False)
        self._mutate(self.engine.stop,live["id"])
        self._slot("active-replacement",self.base,False)
        self._mutate(self.engine.start,new)
        self._slot("scope-reader",mounts,True)
        state=self.engine.reader_health(new)
        if state=="ready":
            self._safe(True)
            return {"transaction":doc["transaction"],"readerImage":PINS["scope-reader"]["digest"],"mode":"verified"}
        # A known health refusal is distinct from an unknown return/driver exception.
        # Only the sealed corrected rollback role is ever eligible to start.
        need(state=="unhealthy","native-recovery-indeterminate")
        self._slot("rollback-variant",self.base,False)
        self._mutate(self.engine.stop,new)
        self._slot("scope-reader",mounts,False)
        self._slot("active-replacement",self.base,False)
        self._mutate(self.engine.start,back["id"])
        self._slot("rollback-variant",self.base,True)
        need(self.engine.rollback_health(back["id"])=="ready","native-rollback-unverified")
        self._safe(True)
        return {"transaction":doc["transaction"],"rollbackImage":PINS["rollback-variant"]["digest"],"mode":"verified-rollback"}
