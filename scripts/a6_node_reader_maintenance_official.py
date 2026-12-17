"""Root A6 entry for reader maintenance check-only. No Docker writes."""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import stat
import subprocess

import a6_node_reader_maintenance_profile as profile
import a6_post_v3_backup as post
from a6_operational_window import github_hold
from a6_production_backup import ProductionBackupError

WINDOW = "odisseu-v0230-ec0c73e-20261211"
LOCK_DIR = Path("/home/caioclavico/.odisseu-a6-window")
EVIDENCE = Path("/root/a6-reader-maintenance-evidence")
NAMES = {"node":"odisseu-a6-node","jvm":"odisseu-a6-jvm",
         "rollbackNode":"odisseu-a6-node-previous","rollbackJvm":"odisseu-a6-jvm-previous"}
HEX = r"[a-f0-9]{64}"


def require(ok, reason):
    if not ok:
        raise ProductionBackupError(reason)


@contextmanager
def official_lock():
    uid=pwd.getpwnam("caioclavico").pw_uid
    directory=LOCK_DIR.lstat()
    require(LOCK_DIR.resolve(strict=True)==LOCK_DIR and stat.S_ISDIR(directory.st_mode)
            and directory.st_uid==uid and not directory.st_mode & 0o027,
            "reader-maintenance-lock-invalid")
    d=os.open(LOCK_DIR,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        fd=os.open("a6-window.lock",os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=d)
        try:
            s=os.fstat(fd)
            require(stat.S_ISREG(s.st_mode) and s.st_nlink==1 and s.st_uid==uid and not s.st_mode & 0o007,
                    "reader-maintenance-lock-invalid")
            try:
                fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise ProductionBackupError("reader-maintenance-window-active") from exc
            def held():
                p=os.stat("a6-window.lock",dir_fd=d,follow_symlinks=False)
                current=LOCK_DIR.lstat()
                return (s.st_ino,s.st_dev,directory.st_ino,directory.st_dev)==(
                         p.st_ino,p.st_dev,current.st_ino,current.st_dev)
            require(held(),"reader-maintenance-lock-invalid")
            yield held
        finally:
            os.close(fd)
    finally:
        os.close(d)


def _docker(*args):
    require(args[0] in ("inspect","ps"),"reader-maintenance-read-only")
    r=subprocess.run(["/usr/bin/docker",*args],timeout=20,stdin=subprocess.DEVNULL,
                     stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,check=False,text=True)
    require(r.returncode==0 and len(r.stdout)<=65536,"reader-maintenance-observation-unavailable")
    return r.stdout


def _measure():
    rows={}
    for role,name in NAMES.items():
        row=_docker("inspect","--format",
                    "{{.Id}}|{{.Image}}|{{.State.Status}}|{{if .State.Health}}{{.State.Health.Status}}{{end}}|{{.HostConfig.AutoRemove}}",
                    name).strip().split("|")
        require(len(row)==5 and row[4] in ("true","false"),"reader-maintenance-observation-unavailable")
        rows[role]=dict(id=row[0],image=row[1],state=row[2],health=row[3],autoRemove=row[4]=="true")
    rows_mounts=json.loads(_docker("inspect","--format","{{json .Mounts}}",NAMES["node"]))
    mount_order={"/app/.wwebjs_auth_a6_cutover":0,"/app/data":1}
    require(type(rows_mounts) is list and len(rows_mounts)==2
            and all(m["Destination"] in mount_order for m in rows_mounts),"reader-maintenance-mount-plan-mismatch")
    mounts=tuple((m["Type"],m.get("Name",m["Source"]),m["Destination"],m["RW"])
                 for m in sorted(rows_mounts,key=lambda x:mount_order[x["Destination"]]))
    require(mounts[1][1]=="odisseu-a6-cutover-data" and Path(mounts[0][1]).is_dir(),
            "reader-maintenance-mount-plan-mismatch")
    holders=_docker("ps","--filter","volume=odisseu-a6-cutover-datomic","--format","{{.Names}}").splitlines()
    return rows,mounts,holders


def check(admin, window):
    require(os.geteuid()==0,"reader-maintenance-root-required")
    require(window==WINDOW,"reader-maintenance-window-not-enrolled")
    try:
        with official_lock() as held:
            hold=github_hold()
            require(hold.read()=="true","hold_not_protected")
            source=post.plan(window)
            require(source["imageSha"]==profile.SOURCE and source["nodeDigest"]==profile.EXPECTED["node"][0]
                    and source["jvmDigest"]==profile.EXPECTED["jvm"][0]
                    and source["rollbackNodeDigest"]==profile.EXPECTED["rollbackNode"][0]
                    and source["rollbackJvmDigest"]==profile.EXPECTED["rollbackJvm"][0],
                    "reader-maintenance-source-plan-mismatch")
            before=_measure()
            rows,mounts,holders=before
            topology=profile.check_topology(hold=True,containers=rows,node_mounts=mounts,
                declared_mounts=mounts+profile.EXTRA_MOUNTS,datomic_exclusive=holders==[NAMES["jvm"]])
            backup=admin.status(window)
            require(backup.get("manifestVerified") is True and backup.get("restoreIsolated") is True
                    and type(backup.get("manifestSha256")) is str
                    and re.fullmatch(HEX,backup["manifestSha256"]),"reader-maintenance-backup-not-verified")
            artifact=profile.verify_archive(EVIDENCE)
            require(hold.read()=="true" and held() and _measure()==before and post.plan(window)==source,
                    "reader-maintenance-origin-drift")
            report={"mode":"check-only","sourceWindow":window,"artifact":artifact,
                    "topology":topology,"planSha256":post.digest(source),
                    "backupManifestSha256":backup["manifestSha256"],"holdProtected":True,
                    "authorizationIssued":False,"deploymentStarted":False}
            report["checkSha256"]=hashlib.sha256(post.canonical(report)).hexdigest()
            return report
    except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as exc:
        if isinstance(exc, ProductionBackupError):
            raise
        raise ProductionBackupError("reader-maintenance-preflight-blocked") from None
