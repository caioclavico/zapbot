"""Match the operational package to an independent, root-owned VM enrollment."""
import hashlib,json,os,re,stat
from pathlib import Path

HOST_NAME="odisseu-core"
ROOT=Path("/etc/odisseu-a6")
BINDING=ROOT/"first-origin-runtime-binding.json"
RELEASE="e9403a04715ca3ba6e7c67be638d805b262a6c6a"
HEX=re.compile(r"[a-f0-9]{64}\Z")
DIG=re.compile(r"sha256:[a-f0-9]{64}\Z")
ROLES={"host","candidate","active-replacement","scope-reader","rollback-variant"}
READER="sha256:03878820d6155e28ae5d822f9e647e51608ea15d46d2364a6b5515146d1674ed"
ROLLBACK="sha256:c5e3cd1f2a7a29a2c96df4d8eae34c107761754692c7203c49d47d795eb8ac5e"
TEXT_SHA="7384cb660227bae9ea6e1b11fb2bc9969588c6380ef18b7a33fee254b44e6867"
PREVIEW="9b5dce2f39d36f95b76b0a076919f03a94644318c59301c56dc6c93f7cc157aa"
OLD_REAL="sha256:2a8405955f58867255e94857fff4172dbaccbe4aafdeb6ad0096fc7d480d5813"
OLD_PROBE="sha256:9453f3563d7d72f11d80196d22a0d336cd0eb0330ebeedef7bc6c38d93ac9f24"

def need(ok,code):
    if not ok:raise ValueError(code)

def paired(items):
    d={}
    for k,v in items:
        need(k not in d,"runtime-enrollment-duplicate-field")
        d[k]=v
    return d

def protected_bytes(path,limit,mode):
    p=Path(path)
    need(p.is_absolute() and p.resolve(strict=True)==p,"runtime-enrollment-path-drift")
    for a in p.parents:
        s=a.lstat()
        need(stat.S_ISDIR(s.st_mode) and s.st_uid==0 and not s.st_mode&0o022,
             "runtime-enrollment-parent-unprotected")
    fd=os.open(p,os.O_RDONLY|os.O_CLOEXEC|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as f:
        s=os.fstat(f.fileno())
        need(stat.S_ISREG(s.st_mode) and stat.S_IMODE(s.st_mode)==mode and s.st_uid==0
             and s.st_nlink==1 and 0<s.st_size<=limit,"runtime-enrollment-file-unprotected")
        b=f.read(limit+1)
        after=p.lstat()
        need(len(b)==s.st_size and (s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns)==
             (after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns),"runtime-enrollment-file-changed")
    return b

def parse(raw,expected_manifest,machine_identity,expected_roles,expected_archive):
    doc=json.loads(raw,object_pairs_hook=paired)
    keys={"schema","hostname","releaseSha","machineIdentitySha256","kitManifestSha256",
          "previewDigest","archiveBindings","runtimeRoles","kitArchiveSha256","approvedTextSha256","version"}
    need(type(doc) is dict and set(doc)==keys and type(doc["schema"]) is int and doc["schema"]==2 and
         doc["hostname"]==HOST_NAME and doc["releaseSha"]==RELEASE and doc["version"]=="0.23.1" and
         doc["previewDigest"]==PREVIEW and doc["approvedTextSha256"]==TEXT_SHA,
         "runtime-enrollment-release-drift")
    need(type(expected_manifest) is str and HEX.fullmatch(expected_manifest) and
         doc["kitManifestSha256"]==expected_manifest and isinstance(expected_archive,str)
         and HEX.fullmatch(expected_archive) and doc["kitArchiveSha256"]==expected_archive
         and type(machine_identity) is bytes and
         re.fullmatch(rb"[a-f0-9]{32}",machine_identity) is not None and machine_identity!=b"0"*32 and
         doc["machineIdentitySha256"]==hashlib.sha256(machine_identity).hexdigest(),"runtime-enrollment-host-or-kit-drift")
    archive=doc["archiveBindings"]
    need(type(archive) is dict and set(archive)==ROLES and archive==expected_roles,
         "runtime-enrollment-archive-role-drift")
    for role, a in archive.items():
        need(type(a) is dict and set(a)=={"manifest","archiveSha256"} and isinstance(a["manifest"],str)
             and DIG.fullmatch(a["manifest"]) and isinstance(a["archiveSha256"],str) and HEX.fullmatch(a["archiveSha256"]),
             "runtime-enrollment-archive-pin-invalid")
    need(len({x["manifest"] for x in archive.values()})==len(ROLES) and
         archive["scope-reader"]["manifest"]==READER and archive["rollback-variant"]["manifest"]==ROLLBACK and
         not {OLD_REAL,OLD_PROBE}&{x["manifest"] for x in archive.values()},"runtime-enrollment-old-or-reused-image")
    runtimes=doc["runtimeRoles"]
    need(type(runtimes) is dict and set(runtimes)=={"reader","rollback"},"runtime-enrollment-role-invalid")
    for role,n,m in (("reader","odisseu-a6-guarded-reader-staged",READER),("rollback","odisseu-a6-guarded-rollback-staged",ROLLBACK)):
        b=runtimes[role]
        need(type(b) is dict and set(b)=={"name","containerId","imageId","manifest"} and b["name"]==n
             and b["manifest"]==m and isinstance(b["containerId"],str) and HEX.fullmatch(b["containerId"]) and
             b["containerId"]!="0"*64 and isinstance(b["imageId"],str) and DIG.fullmatch(b["imageId"])
             and b["imageId"] not in {OLD_REAL,OLD_PROBE},"runtime-enrollment-role-binding-drift")
    need(runtimes["reader"]["containerId"]!=runtimes["rollback"]["containerId"] and
        runtimes["reader"]["imageId"]!=runtimes["rollback"]["imageId"],"runtime-enrollment-role-alias")
    return doc

def load(expected_manifest,expected_roles,expected_archive):
    import socket
    need(os.geteuid()==0 and socket.gethostname()==HOST_NAME,"runtime-enrollment-not-official-host")
    try:
        raw=protected_bytes(BINDING,32768,0o600)
    except FileNotFoundError:
        raise ValueError("runtime-enrollment-protected-binding-missing") from None
    machine=protected_bytes(Path("/etc/machine-id"),128,0o444).strip()
    return parse(raw,expected_manifest,machine,expected_roles,expected_archive)
