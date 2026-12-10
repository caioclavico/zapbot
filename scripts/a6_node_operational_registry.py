"""Operational Node-only registration guard. Never imports or starts images."""
from __future__ import annotations

from copy import deepcopy
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile

from a6_node_transition_registrar import checksum, need, validate_snapshot, shape, fits, IMG, REV, HEX, BASE, PINS

AUTH = "odisseu-node-only-registration-authorization-v1"
RECORD = "odisseu-node-only-operational-registration-v1"
PROTECTED = ("sourceWindow","sourcePlanHash","checkpointHash","hold","datomic",
             "jvm","rollbackNode","rollbackJvm")
SCOPE_MOUNTS = (
    {"Type":"bind","Source":"/run/odisseu-announcement-scope","Destination":"/run/odisseu-announcement-scope",
     "Mode":"rw","RW":True,"Propagation":"rprivate"},
    {"Type":"bind","Source":"/etc/odisseu-window-link/announcement-scope.key",
     "Destination":"/run/secrets/odisseu-announcement-scope.key",
     "Mode":"ro","RW":False,"Propagation":"rprivate"},
)
ROOT = Path("/etc/odisseu-a6/node-only-registrations")
OPERATOR_KEY = Path("/etc/odisseu-a6/node-only-operator-ed25519.der")
MAX_AGE = 300


def _bytes(value):
    return json.dumps(value,sort_keys=True,ensure_ascii=True,separators=(",",":"),allow_nan=False).encode("ascii")


def _protected(snapshot):
    return {key:snapshot[key] for key in PROTECTED}


def _mounts(observed):
    need(type(observed) is list and all(type(m) is dict and isinstance(m.get("Destination"),str)
         for m in observed),"node-transition-mount-inventory-invalid")
    found={m["Destination"]:m for m in observed}
    need(len(found)==len(observed),"node-transition-mount-inventory-duplicate")
    return found


def canonical_docker_mounts(value):
    """Docker inspection order can vary; preserve every mount field by destination."""
    mounts = _mounts(value)
    return [mounts[key] for key in sorted(mounts)]


def authorization_fields(*, before, artifact, transaction, issued_at, expires_at):
    """Exact fields the separate operator must sign; this function does not authorize."""
    validate_snapshot(before)
    need(shape(artifact,("scope","baseRevision","overlayRevision","imageId","archiveSha256","changes"))
         and artifact["scope"]=="node-preparation-only" and artifact["baseRevision"]==BASE==before["node"]["revision"]
         and fits(REV,artifact["overlayRevision"]) and artifact["overlayRevision"]!=BASE
         and fits(IMG,artifact["imageId"]) and artifact["imageId"] not in
             {before[s]["image"] for s in ("node","jvm","rollbackNode","rollbackJvm")}
         and fits(HEX,artifact["archiveSha256"]) and shape(artifact["changes"],PINS)
         and all(fits(HEX,x) for x in artifact["changes"].values()),"node-transition-build-evidence-invalid")
    need(isinstance(transaction,str) and re.fullmatch(r"[0-9a-f]{48}",transaction)
         and type(issued_at) is int and type(expires_at) is int and 0<expires_at-issued_at<=MAX_AGE,
         "node-transition-authorization-clock-invalid")
    mounts=_mounts(before["node"]["mounts"])
    sealed_mounts=_mounts(list(SCOPE_MOUNTS))
    need(not set(mounts)&set(sealed_mounts),"node-transition-scope-mount-present-on-source")
    return {"purpose":AUTH,"transaction":transaction,"issuedAt":issued_at,"expiresAt":expires_at,
            "sourceWindow":before["sourceWindow"],"sourcePlanHash":before["sourcePlanHash"],
            "checkpointHash":before["checkpointHash"],"protectedHash":checksum(_protected(before)),
            "priorNodeHash":checksum(before["node"]),"nodeImageSha":artifact["overlayRevision"],
            "nodeDigest":artifact["imageId"],"jvmImageSha":before["jvm"]["revision"],
            "jvmDigest":before["jvm"]["image"],"buildHash":checksum(artifact),
            "scopeMountHash":checksum(sealed_mounts)}


def verify_observed_registration(*, before, observed, artifact, authorization, signature,
                                 verify_operator_signature, clock):
    """Verify an independently authorized observation, without persisting anything."""
    need(type(authorization) is dict and type(signature) is bytes and len(signature)==64,
         "node-transition-operator-authorization-required")
    want=authorization_fields(before=before,artifact=artifact,transaction=authorization.get("transaction"),
                               issued_at=authorization.get("issuedAt"),expires_at=authorization.get("expiresAt"))
    need(authorization==want and authorization.get("purpose")==AUTH,
         "node-transition-operator-authorization-mismatch")
    now=clock()
    need(type(now) is int and want["issuedAt"]<=now<want["expiresAt"],
         "node-transition-authorization-expired")
    need(verify_operator_signature(_bytes(want),signature) is True,
         "node-transition-operator-signature-invalid")
    validate_snapshot(observed)
    for field in PROTECTED:
        need(observed[field]==before[field],"node-transition-protected-drift:"+field)
    node=observed["node"]
    need(node["id"]!=before["node"]["id"] and node["image"]==want["nodeDigest"]
         and node["revision"]==want["nodeImageSha"],"node-transition-observed-node-mismatch")
    prior_mounts=_mounts(before["node"]["mounts"])
    expected={**prior_mounts,**_mounts(list(SCOPE_MOUNTS))}
    need(_mounts(node["mounts"])==expected,"node-transition-observed-mounts-mismatch")
    return {"purpose":RECORD,"authorization":want,"signature":signature.hex(),
            "observedNodeHash":checksum(node),"observedAt":now,"fullDeployAuthorized":False,
            "scope":"node-only-registration"}


def _trusted(p, mode, kind):
    p=Path(p)
    need(p.is_absolute() and p.resolve(strict=True)==p,"node-transition-storage-path-invalid")
    for parent in p.parents:
        st=parent.lstat()
        need(st.st_uid==0 and stat.S_ISDIR(st.st_mode) and not st.st_mode&0o022,
             "node-transition-storage-path-untrusted")
    st=p.lstat()
    need(st.st_uid==0 and kind(st.st_mode) and stat.S_IMODE(st.st_mode)==mode,
         "node-transition-storage-not-enrolled")
    return p


def operator_signature(message, sig):
    """The enrolled operator key is independent of status/executor keys."""
    key=_trusted(OPERATOR_KEY,0o444,stat.S_ISREG)
    with tempfile.TemporaryDirectory(prefix="node-operator-verify-") as temp:
        p=Path(temp)
        (p/"msg").write_bytes(message)
        (p/"sig").write_bytes(sig)
        r=subprocess.run(["/usr/bin/openssl","pkeyutl","-verify","-pubin","-keyform","DER",
                          "-inkey",str(key),"-rawin","-in",str(p/"msg"),"-sigfile",str(p/"sig")],
                         stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=5)
        return r.returncode==0


def _put_new(root, doc):
    """Append once, with a directory fsync; no overwrite or promotion."""
    data=_bytes(doc)+b"\n"
    target=root/(doc["authorization"]["transaction"]+".json")
    fd,tmp=tempfile.mkstemp(prefix=".node-registration-",dir=root)
    try:
        with os.fdopen(fd,"wb") as f:
            f.write(data);f.flush();os.fsync(f.fileno())
        try: os.link(tmp,target,follow_symlinks=False)
        except FileExistsError: raise ValueError("node-transition-authorization-already-used") from None
        dfd=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try: os.fsync(dfd)
        finally: os.close(dfd)
    finally:
        os.unlink(tmp)
    return target.name


def read_live_snapshot():
    """Fixed, read-only inventory source for the root adapter on the VM.

    No Docker or filesystem write. Validate the immutable plan/journal
    as the unchanged origin; the separate signed comparison verifies the
    post-transition Node, so the legacy deploy check need not be changed.
    """
    from a6_link_preflight import _terminal
    from a6_operational_window import github_hold
    plan_path=Path("/etc/odisseu-web-deploy/release/plan.json")
    journal_path=Path("/home/caioclavico/.odisseu-a6-window/a6-window-checkpoint.json")
    def read(p):
        fd=os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        with os.fdopen(fd,"rb") as f:
            st=os.fstat(f.fileno())
            need(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and not st.st_mode&0o022
                 and 0<st.st_size<=4*1024*1024,"node-transition-source-file-untrusted")
            raw=f.read(4*1024*1024+1)
            need(len(raw)==st.st_size,"node-transition-source-file-drift")
            return raw
    def docker(*args):
        # The only call sites below issue Docker inspect; no process
        # can be created, affected or moved through this adapter.
        raw=subprocess.run(["/usr/bin/docker",*args],stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                           check=True,timeout=10).stdout
        need(0<len(raw)<=4*1024*1024,"node-transition-inventory-size")
        return json.loads(raw)
    p,j=read(plan_path),read(journal_path)
    plan,journal=json.loads(p),json.loads(j)
    need(_terminal(journal) and plan.get("window")==journal.get("windowId")
         and plan.get("sha")==journal["binding"].get("imageSha")
         and all("sha256:"+str(plan.get(s))==journal["binding"].get(s+"Digest") for s in ("node","jvm")),
         "node-transition-current-origin-not-terminal")
    hold=github_hold()
    need(hold.read()=="true","node-transition-hold-unverified")
    names=("odisseu-a6-node","odisseu-a6-jvm","odisseu-a6-node-previous","odisseu-a6-jvm-previous")
    rows=docker("inspect",*names)
    need(type(rows) is list and len(rows)==4 and
         [r.get("Name") for r in rows]==["/"+n for n in names],"node-transition-container-inventory-mismatch")
    datomic,=docker("volume","inspect","odisseu-a6-cutover-datomic")
    identity={k:datomic.get(k) for k in ("Name","Driver","Mountpoint","Scope","CreatedAt","Options","Labels")}
    snapshot={"sourceWindow":plan["window"],"sourcePlanHash":hashlib.sha256(p).hexdigest(),
              "checkpointHash":hashlib.sha256(j).hexdigest(),"hold":True,
              "datomic":{"name":datomic["Name"],"observationHash":checksum(identity)}}
    for role,c in zip(("node","jvm","rollbackNode","rollbackJvm"),rows):
        image,=docker("image","inspect",c["Image"])
        need(image["Id"]==c["Image"] and image["Architecture"]=="amd64","node-transition-image-inventory-mismatch")
        if role in {"jvm","node"}:
            need(c["State"].get("Health",{}).get("Status")=="healthy","node-transition-runtime-unhealthy")
        snapshot[role]={"id":c["Id"],"image":c["Image"],
                        "revision":image["Config"]["Labels"]["org.opencontainers.image.revision"],
                        "running":c["State"]["Running"],"state":c["State"]["Status"],
                        "autoRemove":c["HostConfig"]["AutoRemove"],"mounts":canonical_docker_mounts(c["Mounts"])}
    need(hold.read()=="true" and read(plan_path)==p and read(journal_path)==j,
         "node-transition-live-origin-changed")
    validate_snapshot(snapshot)
    return snapshot


@contextmanager
def official_node_lock():
    """Use the existing A6 inode; never create or clear the lock."""
    import fcntl
    import pwd
    directory=Path("/home/caioclavico/.odisseu-a6-window")
    uid=pwd.getpwnam("caioclavico").pw_uid
    info=directory.lstat()
    need(directory.resolve(strict=True)==directory and stat.S_ISDIR(info.st_mode)
         and info.st_uid==uid and not info.st_mode&0o027,"node-transition-lock-directory-untrusted")
    d=os.open(directory,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        fd=os.open("a6-window.lock",os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=d)
        try:
            st=os.fstat(fd)
            need(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and st.st_uid==uid
                 and not st.st_mode&0o007,"node-transition-lock-untrusted")
            try: fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError: raise ValueError("node-transition-window-active") from None
            def held():
                live=os.stat("a6-window.lock",dir_fd=d,follow_symlinks=False)
                current=directory.lstat()
                return (live.st_dev,live.st_ino,current.st_dev,current.st_ino)==(
                    st.st_dev,st.st_ino,info.st_dev,info.st_ino)
            need(held(),"node-transition-lock-drift")
            yield held
        finally:
            os.close(fd)
    finally:
        os.close(d)


def register_on_host(*, before, verify_artifact, authorization, signature, clock):
    """Enrolled root operation: fixed live reader, fixed storage, fixed lock."""
    with official_node_lock() as held:
        return register_observed(before=before,read_running_official=read_live_snapshot,
              verify_artifact=verify_artifact, authorization=authorization, signature=signature,
              official_lock=_already_locked,held=held,clock=clock)


@contextmanager
def _already_locked():
    yield


def register_observed(*, before, read_running_official, verify_artifact, authorization, signature,
                      official_lock, held, clock):
    """Persist an operator-authorized registration only after actual Node activation.

    Called by approved root orchestration, not by a browser or rehearsal.
    read_running_official must measure live Docker and independently verify
    the unchanged sealed source; it must never synthesize a proposed Node.
    """
    need(os.geteuid()==0,"node-transition-root-required")
    root=_trusted(ROOT,0o700,stat.S_ISDIR)
    # A fixture or mutating callback must never be supplied by HTTP or CLI.
    with official_lock():
        need(held() is True,"node-transition-lock-unverified")
        origin=deepcopy(before)
        running=deepcopy(read_running_official())
        args=dict(before=origin,observed=running,artifact=verify_artifact(),authorization=authorization,
                  signature=signature,verify_operator_signature=operator_signature,clock=clock)
        record=verify_observed_registration(**args)
        need(held() is True and read_running_official()==running,"node-transition-state-drift")
        # Repeat expiry, signer and exact observations at commit time.
        record=verify_observed_registration(**args)
        return _put_new(root,record)
