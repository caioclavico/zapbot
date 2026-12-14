"""A6 operational preflight. No deploy, token issuance, rollback or restart route."""
from pathlib import Path
import json, os, stat, sys
import profile_check
from host_guard import inode

BASE = Path("/var/lib/odisseu-a6/announcer-guard")
HERE = Path(__file__).resolve().parent
BINDINGS = Path("/etc/odisseu-a6/guarded-reader-artifacts.json")
ARTIFACT_DIR = Path("/var/lib/odisseu-a6/artifacts")
MAX_JSON = 32768

def unique(pairs):
    d={}
    for k,val in pairs:
        if k in d: raise ValueError("duplicate-key")
        d[k]=val
    return d

def strict_file(p,limit=None):
    for part in reversed(p.parents):
        s=part.lstat()
        if not stat.S_ISDIR(s.st_mode) or s.st_uid!=0 or s.st_mode&0o022:
            raise ValueError("guarded-artifact-untrusted-parent")
    fd=os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    stream=os.fdopen(fd,"rb")
    try:
        s=os.fstat(fd)
        if not stat.S_ISREG(s.st_mode) or s.st_uid!=0 or s.st_nlink!=1 or s.st_mode&0o022:
            raise ValueError("guarded-artifact-untrusted")
        if limit is not None and s.st_size>limit:
            raise ValueError("guarded-artifact-too-large")
        return stream
    except Exception:
        stream.close()
        raise

def validate_identities(value):
    if type(value) is not dict or value.keys()!=profile_check.ROLES:
        raise ValueError("guarded-profile-roles-missing")
    return {role:profile_check.check_binding(role,value[role]) for role in sorted(value)}

def checked_preflight(value, source, guard):
    # Never read an archive or invoke the guard callback until all roles pass.
    report=validate_identities(value)
    for role in sorted(report):
        with source(role) as data:
            profile_check.verify_archive(role,value[role],data)
    guard()
    return {"state":"preflight-only","digests":{k:v["digest"] for k,v in report.items()},
            "executionAuthorized":False,"servicesChanged":False}

def local_guard():
    directory=inode(BASE,directory=True)
    lock=inode(BASE/"announcer-resume.lock")
    ready=inode(BASE/"ready")
    if lock==ready or lock==directory: raise ValueError("guarded-object-alias")
    if os.path.lexists(BASE/"recovery-pending"): raise ValueError("guarded-recovery-pending")

def main():
    if sys.argv[1:]!=["--guarded-reader-check"]:
        raise ValueError("guarded-command-denied")
    if os.geteuid()!=0: raise ValueError("guarded-root-required")
    package=json.loads((HERE/"pinned-profile.json").read_text(),object_pairs_hook=unique)
    if package!=profile_check.PINS: raise ValueError("guarded-profile-package-mismatch")
    with strict_file(BINDINGS,MAX_JSON) as s:
        binding=json.loads(s.read(),object_pairs_hook=unique)
    out=checked_preflight(binding,lambda role:strict_file(ARTIFACT_DIR/("host-guard-source.tar" if role=="host" else role+".oci.tar")),local_guard)
    out["runtimeMountsVerified"]=False
    out["operationalAction"]="blocked-until-runtime-mount-and-admission-verification"
    return out
