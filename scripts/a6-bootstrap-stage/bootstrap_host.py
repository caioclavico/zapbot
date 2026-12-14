"""Fixed host adapter for staging only. No sudo grants or execution entry."""
import hashlib
import json
import os
import secrets
import shutil
import socket
import stat
import subprocess
import sys
from pathlib import Path

from enrollment_profile import RELEASE, PREVIEW, paired, protected_bytes
from first_origin_scope_stage import (APPROVED_TEXT, WINDOW, official_origin, verify_cold_backup,
                                      KEY_DIRECTORY, KEY_NAME, verify_key)
from first_origin_runtime_factory import verify_jvm_base, ROOT, DATA
from first_origin_probe import _fingerprint, _rollback, _snapshot
from official_observations import official_hold
from staging_entry import CANDIDATE, CATALOG_SHA, DockerStage, exact_catalog, stage
from controlled_oci_import import _stage_only, ROLES, CTR
from inert_staging_boundary import OLD_GENERATION, require

BASE=Path("/var/lib/odisseu-a6")
INPUT=BASE/"first-origin-bootstrap"
GUARD=BASE/"announcer-guard"
SOCKET=Path("/run/odisseu-release-scope-reader-1a9b909")
BINDING=Path("/etc/odisseu-a6/first-origin-staging-context.json")
FILES={"scope-reader":"scope-reader.oci.tar","rollback-variant":"rollback-variant.oci.tar"}
APPROVED_TEXT_FILE=INPUT/"announcement-approved.txt"
WORK=INPUT/"work"

def fixed_run(args):
    return subprocess.run(args,stdin=subprocess.DEVNULL,capture_output=True,text=True,
                          timeout=10,check=False,env={"PATH":"/usr/bin:/bin","LANG":"C"})

def protected_dirs(path):
    for p in (path,*path.parents):
        s=p.lstat()
        require(stat.S_ISDIR(s.st_mode) and s.st_uid==0 and not s.st_mode&0o022,
                "bootstrap-directory-untrusted")

def open_role(role):
    protected_dirs(INPUT)
    p=INPUT/FILES[role]
    fd=os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK)
    f=os.fdopen(fd,"rb")
    s=os.fstat(fd)
    if not (stat.S_ISREG(s.st_mode) and s.st_uid==0 and s.st_nlink==1 and not s.st_mode&0o022):
        f.close()
        raise ValueError("bootstrap-role-file-unprotected")
    return f

def provision_paths(identity,transaction):
    # All six paths are new in this operation. No compatibility/migration of
    # existing credentials, marker, guard, scope socket, or registration.
    owned=[]
    def delete():
        for p,device,inode,kind in reversed(owned):
            now=p.lstat()
            require((now.st_dev,now.st_ino,stat.S_IFMT(now.st_mode))==(device,inode,kind),
                    "bootstrap-cleanup-file-ownership-indeterminate")
            (p.rmdir if stat.S_ISDIR(kind) else p.unlink)()
    def remember(p):
        s=p.lstat()
        owned.append((p,s.st_dev,s.st_ino,stat.S_IFMT(s.st_mode)))
    def mkdir(p,mode,uid=0):
        protected_dirs(p.parent)
        p.mkdir(mode=mode)
        remember(p)
        os.chown(p,uid,uid,follow_symlinks=False)
        p.chmod(mode,follow_symlinks=False)
    def write(p,data,mode,uid=0):
        fd=os.open(p,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,mode)
        with os.fdopen(fd,"wb") as f:
            remember(p)
            f.write(data);f.flush()
            os.fchown(fd,uid,uid);os.fchmod(fd,mode);os.fsync(fd)
    try:
        require(not any(os.path.lexists(p) for p in (GUARD,SOCKET,KEY_DIRECTORY,BINDING)),
                "bootstrap-preexisting-state")
        mkdir(GUARD,0o755)
        write(GUARD/"announcer-resume.lock",b"",0o644)
        mkdir(KEY_DIRECTORY,0o700)
        write(KEY_DIRECTORY/KEY_NAME,secrets.token_bytes(32),0o400,1000)
        verify_key()
        mkdir(SOCKET,0o700,1000)
        doc={"schema":1,"mode":"staging-only","kitArchiveSha256":CANDIDATE,"transaction":transaction,
             "release":RELEASE,"approvedTextSha256":APPROVED_TEXT,
             "identity":dict(zip(("window","origin","releaseSha","nodeDigest","jvmDigest","preview"),identity))}
        write(BINDING,(json.dumps(doc,sort_keys=True)+"\n").encode(),0o600)
        # Nothing creates a listening socket, marks the guard ready, or clears a recovery marker.
        return delete
    except Exception:
        delete()
        raise

def main():
    require(sys.argv[1:]==["--prepare-stopped-reader-and-rollback"],"bootstrap-exact-verb-required")
    require(os.geteuid()==0 and socket.gethostname()=="odisseu-core" and sys.platform=="linux",
            "bootstrap-not-official-host")
    protected_dirs(INPUT);protected_dirs(WORK)
    require(ROOT.resolve(strict=True).name==OLD_GENERATION,"bootstrap-generation-changed")
    raw=protected_bytes(INPUT/"ROLE-BINDINGS.json",32768,0o444)
    catalog=exact_catalog(raw)
    require(hashlib.sha256(protected_bytes(APPROVED_TEXT_FILE,32768,0o400)).hexdigest()==APPROVED_TEXT,
            "bootstrap-approval-text-drift")
    # The root-controlled metadata-only observation is deliberately not the
    # signing operation or operational enrollment. It expires independently.
    master=protected_bytes(INPUT/"master-observed.json",4096,0o400)
    m=json.loads(master,object_pairs_hook=paired)
    import time
    require(set(m)=={"release","observedAt","kitArchiveSha256","roleCatalogSha256"} and
            type(m["observedAt"]) is int and 0<=int(time.time())-m["observedAt"]<=900 and
            m["release"]==RELEASE and m["kitArchiveSha256"]==CANDIDATE and m["roleCatalogSha256"]==CATALOG_SHA,
            "bootstrap-fresh-master-evidence-missing")
    require(official_hold() is True,"bootstrap-hold-off")
    docker=DockerStage()
    baseline={}
    def verify_baseline():
        verify_jvm_base(docker)
        node=docker.inspect("odisseu-a6-node")
        state=(_fingerprint(node),_rollback(docker.inspect("odisseu-a6-node-previous")),
               _snapshot(Path(DATA)/"validated-release"))
        if not baseline:baseline["observed"]=state
        require(baseline["observed"]==state,"bootstrap-live-state-drift")
        return node
    verify_baseline()
    origin,_=verify_cold_backup()
    d=fixed_run(["/usr/bin/docker","info","--format","{{json .DriverStatus}}"])
    require(d.returncode==0 and "io.containerd.snapshotter.v1" in d.stdout and
            shutil.disk_usage(WORK).free>=10*1024**3,"bootstrap-engine-or-capacity")
    def verify_authority():
        require(official_hold() is True and ROOT.resolve(strict=True).name==OLD_GENERATION and
                official_origin()==origin and 0<=int(time.time())-m["observedAt"]<=900,
                "bootstrap-authority-or-origin-changed")
        return {"release":RELEASE,"version":"0.23.1","kitArchiveSha256":CANDIDATE,"hold":True,
                "approvedTextSha256":APPROVED_TEXT,"preview":PREVIEW,"window":WINDOW,"origin":origin}
    imported={}
    def list_tags():
        r=fixed_run([CTR,"--namespace","moby","images","list"])
        require(r.returncode==0,"bootstrap-image-observation-failed")
        return {f[0]:f[2] for l in r.stdout.splitlines() if len(f:=l.split())>=3}
    def import_verified(configs,working):
        old=list_tags()
        require(not any(tag in old for tag,_ in ROLES.values()),"bootstrap-tag-collision")
        for tag,digest in ROLES.values(): imported[tag]=digest
        v=_stage_only({"mode":"staging-only","startsAllowed":False,
                       "roles":{role:d for role,(_,d) in ROLES.items()}},
                      lambda role:(open_role(role),catalog[role]["archiveSha256"]),
                      lambda:verify_authority()["hold"],official_hold,working)
        require(v["artifacts"]==configs,"bootstrap-imported-role-mismatch")
    try:
        return stage(docker=docker,verify_authority=verify_authority,catalog_raw=raw,
            open_payload=open_role,verify_baseline=verify_baseline,import_verified=import_verified,
            provision=provision_paths,working_dir=WORK,transaction=secrets.token_hex(32))
    except Exception:
        # Never remove a tag after a result whose container ownership is uncertain.
        if not docker.owned and imported:
            found=list_tags()
            for tag,digest in imported.items():
                if tag in found:
                    require(found[tag]==digest,"bootstrap-import-cleanup-indeterminate")
                    r=fixed_run([CTR,"--namespace","moby","images","rm",tag])
                    require(r.returncode==0,"bootstrap-import-cleanup-refused")
        raise

if __name__=="__main__":
    try: print(json.dumps(main(),sort_keys=True))
    except (ValueError,OSError) as error:
        print(str(error) if isinstance(error,ValueError) else "bootstrap-required-input-or-local-io-failed",file=sys.stderr)
        sys.exit(2)
