"""Test-only signed admission and durable acceptance; no production entry point."""
import hashlib
import http.client
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path

ROOT=Path("/var/lib/odisseu-a6-test-origin")
AUTH=Path("/etc/odisseu-a6-test-origin")
HEX=re.compile(r"[0-9a-f]{64}\Z")


def need(x, error):
    if not x:
        raise ValueError(error)


def enc(x):
    return (json.dumps(x,sort_keys=True,separators=(",",":"))+"\n").encode()


def sha(x):
    return hashlib.sha256(x).hexdigest()


def obj(x):
    def unique(items):
        o=dict(items)
        need(len(items)==len(o),"test-origin-duplicate-key")
        return o
    o=json.loads(x,object_pairs_hook=unique)
    need(isinstance(o,dict),"test-origin-object-required")
    return o


def private_dir(p):
    p=Path(p)
    st=p.lstat()
    need(p.resolve(strict=True)==p and stat.S_ISDIR(st.st_mode) and st.st_uid==0
         and stat.S_IMODE(st.st_mode)==0o700,"test-origin-directory-untrusted")
    return st


def private(p, limit=1024*1024):
    with os.fdopen(os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as f:
        st=os.fstat(f.fileno())
        need(stat.S_ISREG(st.st_mode) and st.st_uid==0 and st.st_nlink==1
             and stat.S_IMODE(st.st_mode)==0o600 and 0<st.st_size<=limit,"test-origin-file-untrusted")
        raw=f.read(limit+1)
        need(len(raw)==st.st_size,"test-origin-file-drift")
        return raw


def observe():
    need(os.geteuid()==0 and Path("/proc/1/comm").read_text().strip()=="systemd",
         "test-origin-real-systemd-required")
    def meta(path):
        conn=http.client.HTTPConnection("169.254.169.254",timeout=2)
        try:
            conn.request("GET","/computeMetadata/v1/"+path,headers={"Metadata-Flavor":"Google"})
            resp=conn.getresponse()
            data=resp.read(257)
            need(resp.status==200 and resp.getheader("Metadata-Flavor")=="Google"
                 and 0<len(data)<=256,"test-origin-metadata-untrusted")
            return data.decode("ascii").strip()
        finally:
            conn.close()
    return {"instanceId":meta("instance/id"),"projectNumber":meta("project/numeric-project-id"),
            "zone":meta("instance/zone").rsplit("/",1)[-1],
            "name":meta("instance/name"),"hostname":os.uname().nodename.split(".",1)[0],
            "hardwareSha256":sha(Path("/sys/class/dmi/id/product_uuid").read_bytes()),
            "machineSha256":sha(Path("/etc/machine-id").read_bytes())}


def verify_signature(payload, signature, public_key):
    need(len(signature)==64,"test-origin-signature-invalid")
    with tempfile.TemporaryDirectory(prefix="verify-",dir=ROOT) as t:
        d=Path(t)
        for n,data in {"message":payload,"signature":signature,"pub":public_key}.items():
            (d/n).write_bytes(data)
        r=subprocess.run(["/usr/bin/openssl","pkeyutl","-verify","-pubin",
                          "-inkey",str(d/"pub"),"-rawin","-in",str(d/"message"),
                          "-sigfile",str(d/"signature")],capture_output=True,timeout=8)
        need(r.returncode==0,"test-origin-signature-invalid")


def denied_instance_digest(instance_id):
    need(isinstance(instance_id,str) and re.fullmatch(r"[1-9][0-9]{0,19}",instance_id),
         "test-origin-instance-id-invalid")
    return sha(b"odisseu-a6-test-origin/deny-gce-instance-id/v1\0"+instance_id.encode("ascii"))


def check_enrollment(enrollment, host, plan_raw, deny_digest):
    need(set(enrollment)=={"purpose","host","planSha256","backupId","seedSha256",
                             "sourceFilesystem","restoreFilesystem","verifierPublicSha256","auditImage"}
         and enrollment["purpose"]=="odisseu-isolated-lab-v1", "test-origin-purpose-refused")
    need(host==enrollment["host"] and isinstance(deny_digest,str) and HEX.fullmatch(deny_digest)
         and denied_instance_digest(host["instanceId"])!=deny_digest
         and host["name"]==host["hostname"],"test-origin-host-refused")
    need(all(isinstance(enrollment[k],str) and HEX.fullmatch(enrollment[k])
             for k in ("planSha256","backupId","seedSha256","verifierPublicSha256")),
         "test-origin-digest-shape")
    plan=obj(plan_raw)
    need(set(plan)=={"purpose","host","backupId","dataset","seedSha256"}
         and plan=={"purpose":enrollment["purpose"],"host":host,
                    "backupId":enrollment["backupId"],"dataset":"disposable-test-v1",
                    "seedSha256":enrollment["seedSha256"]} and sha(plan_raw)==enrollment["planSha256"],
         "test-origin-plan-divergent")
    need(all(type(enrollment[k]) is int and enrollment[k]>0 for k in
             ("sourceFilesystem","restoreFilesystem")) and
         enrollment["sourceFilesystem"]!=enrollment["restoreFilesystem"],
         "test-origin-restore-not-independent")
    need(isinstance(enrollment["auditImage"],str) and re.fullmatch(r"sha256:[0-9a-f]{64}",enrollment["auditImage"]), "test-origin-audit-image-invalid")
    return plan


def enrollment(*, boot_bound_observer=None):
    private_dir(ROOT)
    private_dir(AUTH)
    # Local pins must be registered privately by the lab provisioning operator,
    # not supplied by the plan or by the accepted backup.
    pins=obj(private(AUTH/"trust.json"))
    need(set(pins)=={"issuerPublicSha256","productionInstanceIdSha256"}
         and isinstance(pins["productionInstanceIdSha256"],str)
         and HEX.fullmatch(pins["productionInstanceIdSha256"]),"test-origin-trust-invalid")
    issuer=private(AUTH/"issuer.pub",4096)
    need(sha(issuer)==pins["issuerPublicSha256"],"test-origin-issuer-divergent")
    raw=private(ROOT/"enrollment.json")
    verify_signature(raw,private(ROOT/"enrollment.sig",128),issuer)
    enrolled=obj(raw)
    plan_raw=private(ROOT/"plan.json")
    host=observe() if boot_bound_observer is None else boot_bound_observer()
    plan=check_enrollment(enrolled,host,plan_raw,pins["productionInstanceIdSha256"])
    return enrolled,plan,host,sha(raw)

def physical_manifest(p):
    root=private_dir(p)
    rows={}
    nbytes=0
    def failed_walk(exc):
        raise ValueError("test-origin-backup-traversal-incomplete") from exc
    for directory, dirs, names in os.walk(p,followlinks=False,onerror=failed_walk):
        for name in sorted(dirs+names):
            path=Path(directory)/name
            st=path.lstat()
            need(st.st_dev==root.st_dev and not path.is_symlink()
                 and (stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode)),
                 "test-origin-backup-tree-untrusted")
            if stat.S_ISREG(st.st_mode):
                need(st.st_nlink==1,"test-origin-backup-hardlink")
                nbytes+=st.st_size
                need(len(rows)<4096 and nbytes<2**31,"test-origin-backup-limit")
                with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as f:
                    t=os.fstat(f.fileno())
                    need((t.st_dev,t.st_ino,t.st_size)==(st.st_dev,st.st_ino,st.st_size),
                         "test-origin-backup-drift")
                    h=hashlib.sha256()
                    for chunk in iter(lambda:f.read(1048576),b""):
                        h.update(chunk)
                    need(os.fstat(f.fileno()).st_mtime_ns==t.st_mtime_ns,"test-origin-backup-drift")
                rows[path.relative_to(p).as_posix()]={"sha256":h.hexdigest(),"bytes":st.st_size}
    need(bool(rows),"test-origin-empty-backup")
    return rows


def write_new(path, data):
    with os.fdopen(os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600),"wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    d=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        os.fsync(d)
    finally:
        os.close(d)


def lineage(e,host,enroll_hash,manifest):
    return {"purpose":e["purpose"],"kind":"LOCAL_TEST_BACKUP_AND_RESTORE_V1",
            "host":host,"enrollmentSha256":enroll_hash,"planSha256":e["planSha256"],
            "backupId":e["backupId"],"manifestSha256":sha(enc(manifest)),
            "seedSha256":e["seedSha256"],"sourceFilesystem":e["sourceFilesystem"],
            "restoreFilesystem":e["restoreFilesystem"]}


def create_cold_backup(e,host,enroll_hash):
    # The synthetic Datomic writer must already have been gracefully drained.
    # A read-only mounted seed pins the immutable result received from that stage.
    seed=ROOT/"seed"/"db"
    backup=ROOT/"backup"
    restore=ROOT/"restore"
    seed_device=private_dir(seed).st_dev
    need(seed_device not in {e["sourceFilesystem"],e["restoreFilesystem"]} and
         os.statvfs(seed).f_flag & os.ST_RDONLY,"test-origin-cold-seed-not-isolated")
    need(private_dir(backup).st_dev==e["sourceFilesystem"] and
         private_dir(restore).st_dev==e["restoreFilesystem"] and
         os.path.ismount(backup) and os.path.ismount(restore) and
         not os.statvfs(backup).f_flag & os.ST_RDONLY and
         not os.statvfs(restore).f_flag & os.ST_RDONLY,"test-origin-target-filesystems-divergent")
    manifest=physical_manifest(seed)
    need(sha(enc(manifest))==e["seedSha256"],"test-origin-cold-seed-divergent")
    fact=lineage(e,host,enroll_hash,manifest)
    pending=ROOT/"backup-pending.json"
    measured=ROOT/"backup-lineage.measured.json"
    if measured.exists():
        need(private(measured)==enc(fact) and
             physical_manifest(backup/"db")==manifest==physical_manifest(restore/"db"),
             "test-origin-existing-lineage-divergent")
        return {"testBackupAndRestoreMeasured":True,"reused":True}
    need(not os.path.lexists(backup/"db") and not os.path.lexists(restore/"db"),
         "test-origin-backup-or-restore-already-exists")
    write_new(pending,enc(fact))
    for original,target in ((seed,backup/"db"),(backup/"db",restore/"db")):
        shutil.copytree(original,target)
        os.chmod(target,0o700)
        need(physical_manifest(target)==manifest,"test-origin-copy-divergent")
        subprocess.run(["/usr/bin/sync","-f",str(target)],check=True,timeout=30)
    need(observe()==host and physical_manifest(seed)==manifest,"test-origin-post-copy-drift")
    write_new(measured,enc(fact))
    return {"testBackupAndRestoreMeasured":True,"reused":False}


def observed_files(e, host, enroll_hash):
    source=ROOT/"backup"/"db"
    restored=ROOT/"restore"/"db"
    private_dir(source.parent)
    private_dir(restored.parent)
    need(private_dir(source).st_dev==e["sourceFilesystem"] and
         private_dir(restored).st_dev==e["restoreFilesystem"] and
         os.statvfs(restored).f_flag & os.ST_RDONLY, "test-origin-restore-mount-divergent")
    manifest=physical_manifest(source)
    seed=ROOT/"seed"/"db"
    need(private_dir(seed).st_dev not in {e["sourceFilesystem"],e["restoreFilesystem"]} and
         os.statvfs(seed).f_flag & os.ST_RDONLY and sha(enc(manifest))==e["seedSha256"] and
         physical_manifest(seed)==manifest==physical_manifest(restored),
         "test-origin-restore-content-divergent")
    # This signing key belongs to the independently enrolled disposable restore
    # verifier. Never copy a production key or accept a rehearsal status.
    pub=private(AUTH/"restore-verifier.pub",4096)
    need(sha(pub)==e["verifierPublicSha256"],"test-origin-restore-key-divergent")
    lineage_raw=private(ROOT/"backup-lineage.json"); lineage_record=obj(lineage_raw)
    issuer=private(AUTH/"issuer.pub",4096)
    need(sha(issuer)==obj(private(AUTH/"trust.json"))["issuerPublicSha256"],
         "test-origin-issuer-divergent")
    verify_signature(lineage_raw,private(ROOT/"backup-lineage.sig",128),issuer)
    need(lineage_record==lineage(e,host,enroll_hash,manifest) and
         private(ROOT/"backup-lineage.measured.json")==lineage_raw,
         "test-origin-lineage-divergent")
    expected={"lineageSha256":sha(lineage_raw),"purpose":e["purpose"],"kind":"TEST_DATOMIC_RESTORE_VERIFIED_V1",
              "host":host,"enrollmentSha256":enroll_hash,"planSha256":e["planSha256"],
              "backupId":e["backupId"],"manifestSha256":sha(enc(manifest)),
              "seedSha256":e["seedSha256"],"sourceFilesystem":e["sourceFilesystem"],
              "restoreFilesystem":e["restoreFilesystem"],"auditImage":e["auditImage"],
              "auditResult":"DATOMIC_RESTORED_FIXTURE_OK"}
    return expected,manifest,pub


def restore_verified(e,host,enroll_hash):
    expected,manifest,pub=observed_files(e,host,enroll_hash)
    raw=private(ROOT/"restore-proof.json")
    verify_signature(raw,private(ROOT/"restore-proof.sig",128),pub)
    need(obj(raw)==expected,"test-origin-restore-proof-divergent")
    need(manifest==physical_manifest(ROOT/"seed"/"db")==physical_manifest(ROOT/"backup"/"db")==physical_manifest(ROOT/"restore"/"db"),
         "test-origin-post-proof-tree-divergent")
    return expected | {"testVerifierProofSha256":sha(raw)}


def verify_datomic_restore(e,host,enroll_hash):
    expected,manifest,pub=observed_files(e,host,enroll_hash)
    key=AUTH/"restore-verifier.key"
    private(key,4096)
    derived=subprocess.run(["/usr/bin/openssl","pkey","-in",str(key),"-pubout"],
                           capture_output=True,timeout=8,check=True).stdout
    need(derived==pub,"test-origin-restore-key-divergent")
    docker=["/usr/bin/docker","--host","unix:///run/docker.sock"]
    image=json.loads(subprocess.run(docker+["image","inspect",e["auditImage"]],
                                   capture_output=True,timeout=15,check=True).stdout)
    need(len(image)==1 and image[0]["Id"]==e["auditImage"],"test-origin-audit-image-divergent")
    with tempfile.TemporaryDirectory(prefix="audit-",dir=ROOT) as t:
        work=Path(t)/"db"
        shutil.copytree(ROOT/"restore"/"db",work)
        os.chmod(work,0o700)
        need(physical_manifest(work)==manifest,"test-origin-audit-input-divergent")
        checked=subprocess.run(docker+["run","--rm","--pull=never","--network=none","--restart=no",
              "--cap-drop=ALL","--security-opt=no-new-privileges",
              "--mount",f"type=bind,source={work},target=/audit-storage",e["auditImage"]],
              capture_output=True,timeout=180,check=True)
        need(checked.stdout.splitlines().count(b"DATOMIC_RESTORED_FIXTURE_OK")==1,
             "test-origin-logical-audit-failed")
        need(observe()==host and
             manifest==physical_manifest(ROOT/"backup"/"db")==physical_manifest(ROOT/"restore"/"db"),
             "test-origin-post-audit-drift")
        message=Path(t)/"message"
        message.write_bytes(enc(expected))
        signature=subprocess.run(["/usr/bin/openssl","pkeyutl","-sign","-inkey",str(key),
                                  "-rawin","-in",str(message)],
                                 capture_output=True,timeout=8,check=True).stdout
        verify_signature(message.read_bytes(),signature,pub)
        # A partial proof cannot be accepted. Reconcile it explicitly; do not overwrite.
        for name,data in (("restore-proof.json",message.read_bytes()),("restore-proof.sig",signature)):
            with os.fdopen(os.open(ROOT/name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600),"wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
        d=os.open(ROOT,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            os.fsync(d)
        finally:
            os.close(d)
    return {"testRestoreVerified":True}


def run(action):
    need(action in {"create-backup","accept","status","verify-restore"},"test-origin-action-refused")
    e, plan, host, enroll_hash=enrollment()
    if action=="create-backup":
        return create_cold_backup(e,host,enroll_hash)
    if action=="verify-restore":
        return verify_datomic_restore(e,host,enroll_hash)
    accepted=restore_verified(e,host,enroll_hash)
    need(observe()==host,"test-origin-host-drift")
    payload=enc(accepted|{"acceptance":"TEST_ORIGIN_ACCEPTED_V1"})
    receipt=ROOT/"accepted.json"
    if action=="accept":
        # Stage before publishing, no replacement allowed.
        fd,name=tempfile.mkstemp(prefix=".acceptance-",dir=ROOT)
        try:
            with os.fdopen(fd,"wb") as f:
                f.write(payload)
                f.flush()
                os.fsync(f.fileno())
            os.link(name,receipt,follow_symlinks=False)
        finally:
            os.unlink(name)
        d=os.open(ROOT,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            os.fsync(d)
        finally:
            os.close(d)
    need(private(receipt)==payload,"test-origin-acceptance-divergent")
    return {"testOriginAccepted":True}


if __name__=="__main__":
    import sys
    if len(sys.argv)!=2:
        raise SystemExit("test-origin-action-required")
    try:
        print(json.dumps(run(sys.argv[1])))
    except (ValueError,KeyError,TypeError,OSError,subprocess.SubprocessError):
        raise SystemExit("test-origin-refused")
