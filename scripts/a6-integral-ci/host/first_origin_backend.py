"""Native first-origin coordinator candidate.

This module is not an installed entrypoint. The production factory must provide
the root-enrolled OCI catalog and scope-peer/health authorities; no fallback or
environment-selected authority is accepted here.
"""
import hashlib
import json
import os
import re
import stat
import time
from contextlib import contextmanager
from pathlib import Path

from first_origin_admission import canonical
from first_origin_driver import FirstOriginDriver, Intent, LIVE
from first_origin_probe import DATA_SOURCE, CONTROL_DIR, CONTROL_FILE, ORIGIN, need, preview
from linux_fence_flags import IMMUTABLE, FILE, flags, identity
from release_control_guard import exclusive_existing_lock, no_inflight, read_control

GUARD=Path("/var/lib/odisseu-a6/announcer-guard")
DATA=Path(DATA_SOURCE)
VOL_NAME="odisseu-a6-cutover-data"
LEASE=CONTROL_FILE+".publication-inflight"

def sync(fd):
    os.fsync(fd)

def root_dir(p):
    fd=os.open(p,FILE|os.O_DIRECTORY)
    s=os.fstat(fd)
    try:
        need(p==p.resolve(strict=True) and s.st_uid==0 and not s.st_mode&0o022,
             "first-origin-guard-untrusted")
    except BaseException:
        os.close(fd);raise
    return fd

class Backend:
    def __init__(self,*,api,pins,hold,archives,runtime_bindings,verify_topology,health,reader_session_factory=None):
        # The not-yet-installed factory is the sole source of the private
        # runtime IDs, measured topology, and the scoped authenticated health callback.
        self.api=api;self.pins=dict(pins);self.hold=hold;self.archives=archives
        self.runtime_bindings=runtime_bindings;self.verify_topology=verify_topology;self.health=health;self.reader_session_factory=reader_session_factory
        self.fd=None;self.held=None;self.marker=None;self.fenced=None;self.receipt=None

    @contextmanager
    def lock(self):
        need(os.geteuid()==0 and self.fd is None,"first-origin-lock-invalid")
        gd=root_dir(GUARD)
        try:
            with exclusive_existing_lock(GUARD/"announcer-resume.lock",owner=0) as inner:
                self.fd=gd
                def held():
                    return self.held is held and inner() and identity(gd)==(GUARD.stat().st_dev,GUARD.stat().st_ino)
                self.held=held
                self.marker=self.fenced=self.receipt=None
                try:yield held
                finally:self.held=None;self.fd=None
        finally:os.close(gd)

    def _locked(self):
        need(self.held is not None and self.held() is True,"first-origin-lock-lost")

    def pending(self):
        self._locked()
        try:os.stat("recovery-pending",dir_fd=self.fd,follow_symlinks=False)
        except FileNotFoundError:return False
        return True

    def preflight_locked(self):
        self._locked()
        need(not self.pending(),"first-origin-recovery-pending")
        return preview(api=self.api,hold=self.hold,profile=self.pins)

    def verify_archives(self,pins):
        self._locked()
        return pins==self.pins and self.archives(pins) is True

    def mark_pending(self,tx,request):
        self._locked()
        n=os.open("recovery-pending",os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_CLOEXEC|os.O_NOFOLLOW,0o600,dir_fd=self.fd)
        with os.fdopen(n,"wb") as f:
            f.write(canonical({"transaction":tx,"requestSha256":request,"state":"first-origin-recovery-pending"}))
            f.flush();sync(f.fileno());self.marker=(*identity(f.fileno()),tx,request)
        sync(self.fd)

    def _marker_is(self,tx,request):
        self._locked()
        fd=os.open("recovery-pending",FILE,dir_fd=self.fd)
        try:
            s=os.fstat(fd)
            need(stat.S_ISREG(s.st_mode) and s.st_uid==0 and s.st_nlink==1 and stat.S_IMODE(s.st_mode)==0o600
                 and self.marker==(*identity(fd),tx,request),"first-origin-marker-drift")
            data=os.read(fd,1025)
            need(data==canonical({"transaction":tx,"requestSha256":request,"state":"first-origin-recovery-pending"}),
                 "first-origin-marker-content-drift")
        finally:os.close(fd)

    def _source(self,receipt):
        d=self.api.request("GET","/containers/"+LIVE+"/json")
        state=d["State"]; cfg=d["Config"]
        need(d["Id"]==receipt["sourceContainer"] and d["Image"]==ORIGIN and
             state["Running"] is True and state["StartedAt"]==receipt["sourceStartedAt"] and
             cfg.get("User")=="1000:1000" and
             [x for x in cfg.get("Env",[]) if x.startswith("RELEASE_ANNOUNCEMENT_CONTROL_PATH=")]==
             ["RELEASE_ANNOUNCEMENT_CONTROL_PATH=/app/data/validated-release/control.json"],
             "first-origin-source-drift")
        need(type(state["Pid"]) is int and state["Pid"]>1,"first-origin-source-pid")
        return state["Pid"]

    def suspend_and_fence(self,receipt,tx,request):
        self._marker_is(tx,request)
        need(self.hold() is True,"first-origin-hold-required")
        pid=self._source(receipt)
        d=os.open(DATA/CONTROL_DIR,FILE|os.O_DIRECTORY)
        a=os.open(Path("/proc")/str(pid)/"root/app/data"/CONTROL_DIR,FILE|os.O_DIRECTORY)
        try:
            ds=os.fstat(d)
            need(identity(a)==identity(d)==(receipt["controlDevice"],receipt["controlDirectoryInode"])
                 and ds.st_uid==ds.st_gid==1000 and stat.S_IMODE(ds.st_mode)==0o700,
                 "first-origin-data-drift")
            f=os.open(CONTROL_FILE,FILE,dir_fd=d)
            try:
                value,h=read_control(d,1000)
                need(identity(f)==(receipt["controlDevice"],receipt["openControlInode"])
                     and h==receipt["openControlSha256"] and value["state"]=="open" and
                     not (flags(d)|flags(f))&IMMUTABLE,"first-origin-open-proof-drift")
            finally:os.close(f)
            # Implement the same atomic file update as the incumbent control protocol;
            # never invoke a legacy Docker driver or an unbounded shell.
            tmp=".a6-suspend-"+tx
            n=os.open(tmp,os.O_WRONLY|os.O_CLOEXEC|os.O_NOFOLLOW|os.O_CREAT|os.O_EXCL,0o600,dir_fd=d)
            with os.fdopen(n,"wb") as f:
                os.fchown(f.fileno(),1000,1000)
                reason="signed-reader-maintenance"
                stamp=time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime())
                f.write(canonical({"version":1,"state":"suspended","updatedAt":stamp,"reason":reason})+b"\n")
                f.flush();sync(f.fileno());written=identity(f.fileno())
            need(self.hold() is True and self._source(receipt)==pid,"first-origin-pre-suspend-drift")
            current=os.stat(CONTROL_FILE,dir_fd=d,follow_symlinks=False)
            need((current.st_dev,current.st_ino)==(receipt["controlDevice"],receipt["openControlInode"]) and
                 read_control(d,1000)[1]==receipt["openControlSha256"],"first-origin-open-before-rename-drift")
            os.rename(tmp,CONTROL_FILE,src_dir_fd=d,dst_dir_fd=d);sync(d)
            end=time.monotonic()+10
            while True:
                try:no_inflight(d);break
                except ValueError:
                    need(time.monotonic()<end,"first-origin-announcer-drain-timeout")
                    time.sleep(.05)
            c=os.open(CONTROL_FILE,FILE,dir_fd=d)
            b=os.open(CONTROL_FILE,FILE,dir_fd=a)
            try:
                need(identity(c)==identity(b)==written and read_control(d,1000)[0]["state"]=="suspended",
                     "first-origin-suspend-race")
                flags(d,flags(d)|IMMUTABLE);flags(c,flags(c)|IMMUTABLE)
                sync(c);sync(d)
                need(all(flags(x)&IMMUTABLE for x in (a,b,c,d))
                     and read_control(d,1000)[0]["state"]=="suspended" and self._source(receipt)==pid,
                     "first-origin-legacy-fence-unproved")
                no_inflight(d)
                self.fenced=(identity(d),identity(c),read_control(d,1000)[1])
                self.receipt=receipt
            finally:os.close(b);os.close(c)
        finally:os.close(a);os.close(d)
        return {"transaction":tx,"marker":request,"hold":True,"announcer":"suspended","inflight":False,
                "same_inode":True,"guardedLegacyRoutes":True}

    def first_origin_driver(self,receipt,pins,tx,request):
        need(receipt==self.receipt and pins==self.pins and self.fenced is not None,
             "first-origin-engine-receipt-drift")
        reader=self.runtime_bindings["reader"];rollback=self.runtime_bindings["rollback"]
        need(reader.manifest==pins["scope-reader"] and rollback.manifest==pins["rollback-variant"],
             "first-origin-engine-role-drift")
        def protected():
            self._marker_is(tx,request)
            d=os.open(DATA/CONTROL_DIR,FILE|os.O_DIRECTORY)
            try:
                c=os.open(CONTROL_FILE,FILE,dir_fd=d)
                try:
                    need((identity(d),identity(c),read_control(d,1000)[1])==self.fenced and
                         flags(d)&IMMUTABLE and flags(c)&IMMUTABLE,"first-origin-legacy-fence-lost")
                    need(read_control(d,1000)[0]["state"]=="suspended","first-origin-announcer-reopened")
                    no_inflight(d)
                finally:os.close(c)
            finally:os.close(d)
            return {"hold":self.hold(),"announcer":"suspended","inflight":False,
                    "legacyFence":True,"lockHeld":True,"marker":request}
        intent=Intent(receipt["sourceContainer"],reader.container_id,rollback.container_id,
                      receipt["legacyRollbackContainer"],reader.image_id,rollback.image_id,request)
        need(self.reader_session_factory is not None,"first-origin-persistent-opener-unconfigured")
        launch=self.reader_session_factory(protected,reader)
        return FirstOriginDriver(self.api,intent,protected,self.verify_topology,launch.health,
                                 prepare_reader=launch.prepare_reader)
