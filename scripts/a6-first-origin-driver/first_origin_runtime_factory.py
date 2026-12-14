"""Candidate fixed-root first-origin factory. No caller-selected path or driver."""
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import socket
import stat
import sys

from enrollment_profile import load, protected_bytes, paired, RELEASE, PREVIEW
from native_host_entry import run_from_enrolled_root
from official_observations import Binding, official_hold
from a6_release_scope_reader import read_stable_scope
from first_origin_probe import preview

ROOT=Path("/usr/local/lib/odisseu-a6/current")
ARTIFACTS=Path("/var/lib/odisseu-a6/artifacts")
GUARD="/var/lib/odisseu-a6/announcer-guard"
SCOPE="/run/odisseu-release-scope-reader-1a9b909"
KEY="/etc/odisseu-a6/release-scope-reader-1a9b909.key"
DATA="/var/lib/docker/volumes/odisseu-a6-cutover-data/_data"
SCOPE_CONTEXT=Path("/etc/odisseu-a6/first-origin-scope-context.json")
JVM="sha256:310d507bd1b1cfe8d5a7f086824e77ea2517ba2246bd1d42617d59624c70a583"
WINDOW="odisseu-v0230-ec0c73e-20261211"
CID=r"[0-9a-f]{64}"
NAME=r"(?:odisseu-a6-jvm|odisseu-a6-jvm-previous|odisseu-a6-node|odisseu-a6-node-previous|odisseu-a6-guarded-reader-source|odisseu-a6-guarded-reader-staged|odisseu-a6-guarded-rollback-staged|"+CID+r")"

def need(condition,code):
    if not condition:raise ValueError(code)

class Conn(http.client.HTTPConnection):
    def connect(self):
        self.sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect("/run/docker.sock")

class DockerReadAndRestrictedDriver:
    def __init__(self,bound_ids):
        self.bound_ids=frozenset(bound_ids)
    def request(self,method,path,missing=False,timeout=15):
        sock=Path("/run/docker.sock").lstat()
        need(stat.S_ISSOCK(sock.st_mode) and sock.st_uid==0 and not sock.st_mode&0o002,
             "native-factory-docker-socket-untrusted")
        need((method=="GET" and (path=="/containers/json?all=0" or re.fullmatch(r"/containers/"+NAME+r"/json",path))) or
             (method=="POST" and path.split("/")[2] in self.bound_ids and
              re.fullmatch(r"/containers/"+CID+r"/(?:start|stop\?t=10|rename\?name="+NAME+r")",path)),
             "native-factory-docker-operation-refused")
        c=Conn("localhost",timeout=timeout)
        try:
            c.request(method,path,headers={"Host":"localhost","Connection":"close"})
            r=c.getresponse()
            if r.status==404 and missing and method=="GET":return None
            body=r.read(2*1024*1024+1)
            after=Path("/run/docker.sock").lstat()
            need((sock.st_dev,sock.st_ino)==(after.st_dev,after.st_ino) and len(body)<=2*1024*1024 and
                 r.status==(200 if method=="GET" else 204),"native-factory-docker-indeterminate")
            return json.loads(body,object_pairs_hook=paired) if method=="GET" else True
        finally:c.close()

def verify_jvm_base(api):
    active=api.request("GET","/containers/odisseu-a6-jvm/json")
    retained=api.request("GET","/containers/odisseu-a6-jvm-previous/json")
    need(active["Image"]=="sha256:10689586c4e35f772f57d794709c70443992a76c8b14dc83601b09007767dffd"
         and active["State"]["Running"] is True and active["State"]["Health"]["Status"]=="healthy"
         and retained["Image"]=="sha256:80c8c4155210badd4abe0d8cc81e547c0e2649d1812de8173eff7a74f3ef7c9b"
         and retained["State"]["Running"] is False and retained["HostConfig"].get("AutoRemove") is False,
         "native-factory-jvm-baseline")
    rows=api.request("GET","/containers/json?all=0")
    need(type(rows) is list,"native-factory-live-container-observation")
    writers=[]
    for d in rows:
        for m in d["Mounts"]:
            if m.get("Name")=="odisseu-a6-cutover-datomic" or m.get("Source")=="/var/lib/docker/volumes/odisseu-a6-cutover-datomic/_data":
                if m.get("RW") is True:writers.append(d["Id"])
    need(writers==[active["Id"]],"native-factory-datomic-writer-drift")

def _archive(name,pin):
    path=ARTIFACTS/name
    need(path.resolve(strict=True)==path,"native-factory-artifact-alias")
    for p in path.parents:
        st=p.lstat()
        need(stat.S_ISDIR(st.st_mode) and st.st_uid==0 and not st.st_mode&0o022,"native-factory-artifact-parent")
    fd=os.open(path,os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW|os.O_CLOEXEC)
    with os.fdopen(fd,"rb") as stream:
        a=os.fstat(stream.fileno())
        need(stat.S_ISREG(a.st_mode) and a.st_uid==0 and a.st_nlink==1 and not a.st_mode&0o022
             and 0<a.st_size<=2**31,"native-factory-artifact-protection")
        digest=hashlib.file_digest(stream,"sha256").hexdigest()
        b=path.lstat()
        need((a.st_dev,a.st_ino,a.st_size,a.st_mtime_ns)==(b.st_dev,b.st_ino,b.st_size,b.st_mtime_ns)
             and digest==pin,"native-factory-artifact-digest")
    return True

def load_factory():
    need(os.geteuid()==0,"native-factory-root-required")
    gen=ROOT.resolve(strict=True)
    need(gen.parent==ROOT.parent/"releases" and re.fullmatch(CID,gen.name),"native-factory-generation-untrusted")
    m=protected_bytes(gen/"guarded-kit-manifest.json",2**18,0o644)
    manifest=json.loads(m,object_pairs_hook=paired)
    kit_sha=hashlib.sha256(m).hexdigest()
    raw=protected_bytes(gen/"guarded"/"operational-role-candidate.json",32768,0o644)
    need(manifest.get("files",{}).get("guarded/operational-role-candidate.json")==hashlib.sha256(raw).hexdigest(),
         "native-factory-profile-not-in-kit-manifest")
    catalog=json.loads(raw,object_pairs_hook=paired)
    trusted=load(kit_sha,catalog)
    pinned={k:v["manifest"] for k,v in catalog.items()}
    roles={k:Binding(v["containerId"],v["imageId"],v["manifest"]) for k,v in trusted["runtimeRoles"].items()}
    readonly=DockerReadAndRestrictedDriver([])
    source=readonly.request("GET","/containers/odisseu-a6-node/json")
    retained=readonly.request("GET","/containers/odisseu-a6-node-previous/json")
    mutating_ids={source["Id"],roles["reader"].container_id,roles["rollback"].container_id}
    need(len(mutating_ids)==3 and retained["Id"] not in mutating_ids,"native-factory-role-alias")
    api=DockerReadAndRestrictedDriver(mutating_ids)
    verify_jvm_base(readonly)
    report=preview(api=readonly,hold=official_hold,profile=pinned)
    verify_jvm_base(readonly)
    need(report["sourceContainer"]==source["Id"] and report["legacyRollbackContainer"]==retained["Id"],
         "native-factory-source-drift")
    context=json.loads(protected_bytes(SCOPE_CONTEXT,4096,0o600),object_pairs_hook=paired)
    need(set(context)=={"releaseSha","window","origin","nodeDigest","jvmDigest","preview"} and
         context["releaseSha"]==RELEASE and context["window"]==WINDOW and context["nodeDigest"]==pinned["candidate"] and
         context["jvmDigest"]==JVM and context["preview"]==PREVIEW and
         isinstance(context["origin"],str) and re.fullmatch(CID,context["origin"]),
         "native-factory-scope-enrollment-drift")
    identity=tuple(context[k] for k in ("window","origin","releaseSha","nodeDigest","jvmDigest","preview"))
    def scope_attest(cid,peers):
        need(cid==roles["reader"].container_id,"native-factory-scope-role-denied")
        value=read_stable_scope(path=SCOPE+"/announcement-scope.sock",key_path=KEY,peers=peers,context=lambda:identity)
        return type(value) is tuple and len(value)>0
    def mounts(r):
        rows=r.get("Mounts",[])
        shaped={m["Destination"]:(m.get("Source"),m.get("RW")) for m in rows}
        need(len(shaped)==len(rows),"native-factory-mount-alias")
        return shaped
    baseline=mounts(source)
    need(set(baseline)=={"/app/data","/app/.wwebjs_auth_a6_cutover"} and baseline["/app/data"]==(DATA,True)
         and baseline["/app/.wwebjs_auth_a6_cutover"][1] is True,"native-factory-baseline-mount-drift")
    def verify_topology(role,row,binding=None):
        b=roles.get(role)
        if b is None or binding is not None and b!=binding:
            return False
        host=row["HostConfig"]
        expected={**baseline,"/run/odisseu-announcer-guard":(GUARD,False)}
        if role=="reader":
            expected.update({"/run/odisseu-release-scope-reader":(SCOPE,False),
                             "/run/secrets/odisseu-release-scope-reader.key":(KEY,False)})
            if row.get("Path")!="/app/scripts/lib/docker-scope-bootstrap":
                return False
        return (row["Id"],row["Image"])==(b.container_id,b.image_id) and row["Config"]["User"]=="1000:1000" and (
            row.get("ImageManifestDescriptor",{}).get("digest")==b.manifest and
            host.get("Privileged") is False and not host.get("CapAdd") and
            host.get("AutoRemove") is False and host.get("PidMode","")!="host" and mounts(row)==expected)
    for role,b in roles.items():
        row=readonly.request("GET","/containers/"+b.container_id+"/json")
        need(row["Name"]=="/"+trusted["runtimeRoles"][role]["name"] and row["State"]["Running"] is False
             and verify_topology(role,row),"native-factory-staged-role-not-official")
    def archives(values):
        return values==pinned and all(_archive(
            "host-native-source.tar" if r=="host" else r+".oci.tar",record["archiveSha256"])
            for r,record in sorted(catalog.items()))
    return report,dict(pins=pinned,archive_verifier=archives,runtime_bindings=roles,
                       verify_topology=verify_topology,scope_attest=scope_attest,api=api)

def main():
    need(os.geteuid()==0 and sys.argv[1:]==["--guarded-reader-execute"],"native-factory-exact-verb")
    raw=sys.stdin.buffer.read(24577)
    need(0<len(raw)<=24576,"native-factory-envelope-limit")
    envelope=json.loads(raw,object_pairs_hook=paired)
    need(type(envelope) is dict and set(envelope)=={"payload","signature"} and
         type(envelope["payload"]) is str and type(envelope["signature"]) is str and
         re.fullmatch(r"[0-9a-f]{128}",envelope["signature"]),"native-factory-envelope")
    _,services=load_factory()
    return run_from_enrolled_root(envelope["payload"].encode("ascii"),bytes.fromhex(envelope["signature"]),**services)
