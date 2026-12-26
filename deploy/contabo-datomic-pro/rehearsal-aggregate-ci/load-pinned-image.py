"""Disposable GitHub-hosted Linux/amd64 CI only, no production tool import."""
import hashlib
import json
import os
from pathlib import Path
import stat
import zipfile
import subprocess
import sys
from types import ModuleType
# Compile exact reviewed sibling source in memory, never a cached pyc.
p=Path(__file__).resolve().with_name("fetch-pinned-artifact.py")
raw=p.read_bytes()
if hashlib.sha256(raw).hexdigest()!="96a46038fa34953541e98e618f895d31b9f70dc7809b4411d2a0919ab95c376a":raise SystemExit("ARTIFACT_HELPER_REFUSED")
pins=ModuleType("artifact_pins");pins.__file__=str(p)
exec(compile(raw,str(p),"exec",dont_inherit=True),pins.__dict__)

def digest_file(path):
    h=hashlib.sha256()
    with path.open("rb") as f:
        for b in iter(lambda:f.read(1024*1024),b""):h.update(b)
    return h.hexdigest()
def docker(args,timeout=30,allow_fail=False):
    env={"PATH":os.environ["PATH"],"LANG":"C.UTF-8"}
    r=subprocess.run(["docker","--context","default",*args],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                     stderr=subprocess.DEVNULL,text=True,timeout=timeout,env=env)
    if not allow_fail:pins.require(r.returncode==0)
    return r
def verified_sidecars(work):
    st=work.stat()
    pins.require(work.resolve(strict=True)==work and st.st_uid==os.getuid() and stat.S_IMODE(st.st_mode)==0o700)
    z=work/"artifact.zip";archive=work/"jvm.tar.gz";manifest=work/"jvm.json"
    for file in (z,archive,manifest):
        st=file.lstat()
        pins.require(stat.S_ISREG(st.st_mode) and st.st_uid==os.getuid() and st.st_nlink==1 and stat.S_IMODE(st.st_mode)==0o600)
    pins.require(z.stat().st_size==pins.ZIP_SIZE and digest_file(z)==pins.ZIP_SHA and manifest.stat().st_size<=65536)
    raw=manifest.read_bytes()
    with zipfile.ZipFile(z) as bundle:
        entries=bundle.infolist()
        pins.require(len(entries)==2 and {e.filename for e in entries}==pins.EXPECTED and bundle.getinfo("jvm.json").file_size<=65536)
        pins.require(bundle.read("jvm.json")==raw)
    row=pins.strict_json(raw)
    pins.require(type(row) is dict and row["sourceImageId"]==pins.IMAGE and row["ref"]==pins.REF
                 and row["revision"]==pins.REVISION and row["platform"]=="linux/amd64" and row["service"]=="jvm"
                 and row["archive"]=="jvm.tar.gz" and row["schema"]==1
                 and type(row["archiveBytes"]) is int and archive.stat().st_size==row["archiveBytes"]
                 and digest_file(archive)==row["archiveSha256"])
    return archive,row

def main():
    pins.gate()
    pins.require(not os.environ.get("GH_TOKEN") and not os.environ.get("DOCKER_HOST") and not os.environ.get("DOCKER_CONTEXT"))
    pins.require(docker(["context","inspect","default","--format","{{.Endpoints.docker.Host}}"]).stdout.strip()=="unix:///var/run/docker.sock")
    pins.require(docker(["version","--format","{{.Server.Os}} {{.Server.Arch}}"]).stdout.strip()=="linux amd64")
    pins.require(not docker(["ps","-aq"]).stdout.strip())
    work=Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)/"a6-pinned-jvm-synthetic-artifact"
    archive,row=verified_sidecars(work)
    pins.require(docker(["image","inspect",pins.REF],allow_fail=True).returncode!=0)
    docker(["load","-i",str(archive)],timeout=180)
    doc=pins.strict_json(docker(["image","inspect",pins.REF]).stdout)
    pins.require(type(doc) is list and len(doc)==1)
    doc=doc[0]
    content=hashlib.sha256(json.dumps({k:doc[k] for k in ("Architecture","Os","Config","RootFS","Created")},
                                      sort_keys=True,separators=(",",":")).encode()).hexdigest()
    pins.require(doc["Id"]==pins.IMAGE and doc["Os"]=="linux" and doc["Architecture"]=="amd64"
                 and doc["Config"]["Labels"]["org.opencontainers.image.revision"]==pins.REVISION
                 and content==row["contentSha256"])
    pins.require(verified_sidecars(work)==(archive,row))
    print("PINNED_AMD64_JVM_IMAGE_VERIFIED")
if __name__=="__main__":
    try:main()
    except Exception:raise SystemExit("PINNED_IMAGE_LOAD_REFUSED")
