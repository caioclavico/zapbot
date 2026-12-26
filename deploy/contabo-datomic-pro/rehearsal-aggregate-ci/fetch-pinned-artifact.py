"""Synthetic CI only: verify one historical public GitHub Actions archive.
No deploy, no data access, no credentials forwarded to blob storage.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile

REPO="caioclavico/zapbot"
ARTIFACT=17647739289
RUN=51302084053
REVISION="dac036b03ea58c018cc403747e5c3c32699d7034"
NAME="a6-jvm-"+REVISION
ZIP_SHA="35eb2ba006866d661932c80d1a5abf5fe64ff0de2d413213a745ff26cdba44da"
ZIP_SIZE=262446085
IMAGE="sha256:8ffe2daf211b68d10c3e4d0f0725a81894d369b5310e7191c69d98560ee3c3b8"
REF="odisseu-jvm:a6-"+REVISION[:12]+"-amd64"
EXPECTED={"jvm.json","jvm.tar.gz"}
API=f"https://api.github.com/repos/{REPO}/actions/artifacts/{ARTIFACT}"
BRANCH="test/a6-streaming-synthetic-pinned-image"

def require(ok):
    if not ok:raise ValueError("pinned-artifact-refused")
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None

def gate():
    require(os.environ.get("GITHUB_ACTIONS")=="true" and os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted"
            and os.environ.get("GITHUB_REPOSITORY")==REPO and os.environ.get("GITHUB_EVENT_NAME")=="pull_request"
            and os.environ.get("GITHUB_BASE_REF")=="dev" and os.environ.get("GITHUB_HEAD_REF")==BRANCH
            and os.uname().sysname=="Linux" and os.uname().machine=="x86_64")
def strict_json(raw):
    def pairs(values):
        out={}
        for k,v in values:
            require(k not in out);out[k]=v
        return out
    return json.loads(raw,object_pairs_hook=pairs)
def verify_metadata(v):
    require(type(v) is dict and v.get("id")==ARTIFACT and v.get("name")==NAME and v.get("expired") is False
            and v.get("size_in_bytes")==ZIP_SIZE and v.get("digest")=="sha256:"+ZIP_SHA)
    run=v.get("workflow_run")
    require(type(run) is dict and run.get("id")==RUN and run.get("head_sha")==REVISION)
def blob_url(location):
    require(type(location) is str and len(location)<=8192)
    p=urllib.parse.urlsplit(location)
    require(p.scheme=="https" and p.username is None and p.password is None and p.port is None
            and not p.fragment and bool(p.path) and bool(p.query))
    require(p.hostname is not None and (re.fullmatch(r"[a-z0-9-]+\.blob\.core\.windows\.net",p.hostname)
                or re.fullmatch(r"[a-z0-9-]+\.actions\.githubusercontent\.com",p.hostname)))
    return location
def read_cap(stream,path,size,expected_hash):
    total=0;hash_=hashlib.sha256()
    fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,"wb") as dst:
        while True:
            b=stream.read(1024*1024)
            if not b:break
            total+=len(b);require(total<=size)
            hash_.update(b);dst.write(b)
        dst.flush();os.fsync(dst.fileno())
    require(total==size and hash_.hexdigest()==expected_hash)
def download(path,token):
    op=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    auth={"Authorization":"Bearer "+token,"Accept":"application/vnd.github+json","X-GitHub-Api-Version":"2022-11-28"}
    with op.open(urllib.request.Request(API,headers=auth),timeout=30) as response:
        require(response.status==200)
        raw=response.read(65537);require(len(raw)<=65536)
        verify_metadata(strict_json(raw))
    try:
        op.open(urllib.request.Request(API+"/zip",headers=auth),timeout=30).close()
        raise ValueError("pinned-artifact-refused")
    except urllib.error.HTTPError as exc:
        try:require(exc.code==302);location=blob_url(exc.headers.get("Location"))
        finally:exc.close()
    # New request with no Authorization, cookie or generic headers.
    with op.open(urllib.request.Request(location,headers={"Accept":"application/octet-stream"}),timeout=60) as response:
        require(response.status==200)
        read_cap(response,path,ZIP_SIZE,ZIP_SHA)
def extract(path,work):
    with zipfile.ZipFile(path) as z:
        entries=z.infolist()
        require(len(entries)==2 and {e.filename for e in entries}==EXPECTED)
        for e in entries:
            mode=(e.external_attr>>16)&0xFFFF
            require(not e.is_dir() and e.flag_bits&1==0 and stat.S_IFMT(mode) in (0,stat.S_IFREG))
            require(0<e.file_size<=(65536 if e.filename=="jvm.json" else 300*1024*1024))
        manifest=z.read("jvm.json");require(len(manifest)<=65536)
        row=strict_json(manifest)
        require(type(row) is dict and set(row)=={"schema","service","revision","platform","ref","archive","archiveSha256",
                 "archiveBytes","imageBytes","reportedImageBytes","sourceImageId","contentSha256","runtimeContract"})
        require(row["schema"]==1 and row["service"]=="jvm" and row["revision"]==REVISION
                and row["platform"]=="linux/amd64" and row["ref"]==REF and row["archive"]=="jvm.tar.gz"
                and row["sourceImageId"]==IMAGE and re.fullmatch(r"[0-9a-f]{64}",row["archiveSha256"]) is not None
                and re.fullmatch(r"[0-9a-f]{64}",row["contentSha256"]) is not None
                and all(type(row[k]) is int and row[k]>0 for k in ("archiveBytes","imageBytes","reportedImageBytes")))
        require(row["archiveBytes"]==z.getinfo("jvm.tar.gz").file_size)
        with z.open("jvm.tar.gz") as stream:
            read_cap(stream,work/"jvm.tar.gz",row["archiveBytes"],row["archiveSha256"])
        fd=os.open(work/"jvm.json",os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,"wb") as f:
            f.write(manifest);f.flush();os.fsync(f.fileno())
    return row
def main():
    gate()
    token=os.environ.pop("GH_TOKEN",None);require(type(token) is str and 0<len(token)<=4096)
    root=Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    work=root/"a6-pinned-jvm-synthetic-artifact"
    work.mkdir(mode=0o700,exist_ok=False)
    path=work/"artifact.zip"
    download(path,token)
    extract(path,work)
    print("PINNED_JVM_ZIP_AND_MANIFEST_VERIFIED")
if __name__=="__main__":
    try:main()
    except Exception:raise SystemExit("PINNED_ARTIFACT_REFUSED")
