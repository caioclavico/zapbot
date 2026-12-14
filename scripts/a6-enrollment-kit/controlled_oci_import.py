"""Controlled OCI import from exact, protected bytes. Never creates or starts a container."""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile

from inert_staging_boundary import SCOPE, ROLLBACK, require

ROLES={
    "scope-reader":("docker.io/library/odisseu-a6-guarded-reader:staged",SCOPE),
    "rollback-variant":("docker.io/library/odisseu-a6-guarded-rollback:staged",ROLLBACK),
}
HEX=re.compile(r"[0-9a-f]{64}\Z")
BLOB=re.compile(r"blobs/sha256/[0-9a-f]{64}\Z")
CTR="/usr/bin/ctr"
MAX=2**31
RESERVE=10*1024**3

def json_unique(raw):
    def pairs(items):
        d={}
        for k,v in items:
            require(k not in d,"staging-oci-duplicate-field")
            d[k]=v
        return d
    return json.loads(raw,object_pairs_hook=pairs)

def verified_layout(archive,*,archive_sha,expected_manifest,tag,out):
    """Rebase an OCI tag; preserve and verify every content-addressed blob."""
    before=os.fstat(archive.fileno())
    require(stat.S_ISREG(before.st_mode) and 0<before.st_size<=MAX and
            HEX.fullmatch(archive_sha) and hashlib.file_digest(archive,"sha256").hexdigest()==archive_sha,
            "staging-oci-archive-integrity")
    archive.seek(0)
    files={}
    with tarfile.open(fileobj=archive,mode="r:") as source:
        for member in source:
            name=member.name.removeprefix("./")
            if member.isdir():
                require(name.rstrip("/") in ("","blobs","blobs/sha256","."),"staging-oci-relative-layout")
                continue
            require(member.isfile() and name not in files and len(files)<1000 and 0<=member.size<=MAX and
                    (name in ("index.json","oci-layout") or BLOB.fullmatch(name)),"staging-oci-invalid-member")
            files[name]=member
        require({"index.json","oci-layout"}<=set(files),"staging-oci-layout-incomplete")
        def small(n,limit):
            m=files[n]
            require(m.size<=limit,"staging-oci-metadata-size")
            return source.extractfile(m).read()
        layout=small("oci-layout",256)
        require(json_unique(layout)=={"imageLayoutVersion":"1.0.0"},"staging-oci-layout-version")
        index=json_unique(small("index.json",65536))
        require(index.get("schemaVersion")==2 and type(index.get("manifests")) is list and
                len(index["manifests"])==1 and index["manifests"][0].get("digest")==expected_manifest,
                "staging-oci-role-manifest-divergent")
        entry=index["manifests"][0]
        def blobref(desc):
            d=desc.get("digest","")
            require(isinstance(d,str) and d.startswith("sha256:") and HEX.fullmatch(d[7:]),
                    "staging-oci-descriptor-kind")
            n="blobs/sha256/"+d[7:]
            require(n in files and type(desc.get("size")) is int and desc["size"]==files[n].size,
                    "staging-oci-descriptor-size")
            return n
        mname=blobref(entry); m=json_unique(small(mname,2**20))
        cname=blobref(m["config"]); config=json_unique(small(cname,2**20))
        require(config.get("architecture")=="amd64" and config.get("os")=="linux" and
                config.get("config",{}).get("User")=="1000:1000","staging-oci-runtime-config")
        layers=m.get("layers")
        require(type(layers) is list and len(layers)>0,"staging-oci-layers-missing")
        allowed={mname,cname,*[blobref(x) for x in layers]}
        require(set(files)-{"index.json","oci-layout"}==allowed,"staging-oci-extra-blobs")
        entry["annotations"]={"io.containerd.image.name":tag,
                              "org.opencontainers.image.ref.name":"staged"}
        index_data=json.dumps(index,sort_keys=True,separators=(",",":")).encode()
        with tarfile.open(out,"w",format=tarfile.PAX_FORMAT) as target:
            for n,data in (("index.json",index_data),("oci-layout",layout)):
                h=tarfile.TarInfo(n);h.mode=0o644;h.size=len(data);target.addfile(h,io.BytesIO(data))
            for n in sorted(allowed):
                # The outer archive was already pinned; verify content before it reaches ctr.
                with source.extractfile(files[n]) as inp:
                    require(hashlib.file_digest(inp,"sha256").hexdigest()==n.rsplit("/",1)[1],
                            "staging-oci-blob-content")
                h=tarfile.TarInfo(n);h.mode=0o644;h.size=files[n].size
                target.addfile(h,source.extractfile(files[n]))
    later=os.fstat(archive.fileno())
    require((before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns,before.st_ctime_ns)==
            (later.st_dev,later.st_ino,later.st_size,later.st_mtime_ns,later.st_ctime_ns),
            "staging-oci-source-raced")
    return m["config"]["digest"]

def _stage_only(plan,open_payload,authority,read_hold,working_dir,run=subprocess.run):
    """Internal to an enrolled root staging verb; never accepts caller paths."""
    require(authority() is True and read_hold() is True and plan=={"mode":"staging-only","startsAllowed":False,
            "roles":{role:digest for role,(_,digest) in ROLES.items()}},
            "staging-import-authorization-missing")
    working_dir=Path(working_dir)
    need_size=0
    binding={}
    for role,(tag,digest) in ROLES.items():
        archive,sha=open_payload(role)
        with archive:
            stat_info=os.fstat(archive.fileno())
            require(stat_info.st_uid==0 and not stat_info.st_mode&0o022 and stat_info.st_nlink==1,
                    "staging-local-archive-unprotected")
            require(shutil.disk_usage(working_dir).free>=RESERVE+2*stat_info.st_size,
                    "staging-disk-reserve")
            with tempfile.TemporaryDirectory(prefix="oci-stage-",dir=working_dir) as tmp:
                out=Path(tmp)/"verified.oci.tar"
                config=verified_layout(archive,archive_sha=sha,expected_manifest=digest,tag=tag,out=out)
                require(authority() is True and read_hold() is True,"staging-import-hold-or-authority-lost")
                result=run([CTR,"--namespace","moby","images","import","--base-name",tag.rsplit(":",1)[0],str(out)],
                           stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                           timeout=180,env={"PATH":"/usr/bin:/bin","LANG":"C"},check=False)
                require(result.returncode==0,"staging-oci-import-refused")
                listed=run([CTR,"--namespace","moby","images","list"],stdin=subprocess.DEVNULL,
                           capture_output=True,text=True,timeout=8,env={"PATH":"/usr/bin:/bin","LANG":"C"},check=False)
                lines=[line.split() for line in listed.stdout.splitlines() if line.split() and line.split()[0]==tag]
                require(listed.returncode==0 and len(lines)==1 and len(lines[0])>=3 and lines[0][2]==digest,
                        "staging-imported-manifest-drift")
                binding[role]={"dockerTag":tag,"manifest":digest,"config":config}
    return {"artifacts":binding,"containersStarted":False,"runtimeEnrollmentIssued":False}
