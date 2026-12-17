"""Offline bridge for the isolated Docker 20.10 host. No Docker command here.

Preserves the configuration digest; the original OCI layout remains the source
for the separately measured test provenance. Does not unpack any layer paths.
"""
import gzip
import hashlib
import json
import re
import tarfile
import tempfile
from pathlib import Path

from environment_acceptance import need, obj

HEX = re.compile(r"[0-9a-f]{64}\Z")
TAG = "odisseu-a6-isolated-node:scope-fd-test"
MANIFEST = "application/vnd.oci.image.manifest.v1+json"
CONFIG = "application/vnd.oci.image.config.v1+json"
LAYER = "application/vnd.oci.image.layer.v1.tar"
LAYER_MAX = 4 * 1024**3
TOTAL_MAX = 16 * 1024**3


def digest_descriptor(desc):
    value=desc["digest"]
    need(isinstance(value,str) and value.startswith("sha256:") and bool(HEX.fullmatch(value[7:])) and
         type(desc["size"]) is int and 0 < desc["size"] <= LAYER_MAX,"test-node-oci-invalid-descriptor")
    return value[7:]


def streaming_sha(file):
    h=hashlib.sha256()
    while chunk := file.read(1024*1024):
        h.update(chunk)
    return h.hexdigest()


def blob(root, desc):
    hexdigest=digest_descriptor(desc)
    p=root/"blobs"/"sha256"/hexdigest
    need(p.is_file() and p.resolve(strict=True)==p and p.stat().st_size==desc["size"],"test-node-oci-blob-drift")
    with p.open("rb") as f:
        need(streaming_sha(f)==hexdigest,"test-node-oci-blob-digest")
    return p


def tar_add(out,name,file,length):
    entry=tarfile.TarInfo(name); entry.size=length; entry.mode=0o600
    out.addfile(entry,file)


def convert(layout,target):
    import io
    root=Path(layout).resolve(strict=True)
    idx=obj((root/"index.json").read_bytes())
    need(idx.get("schemaVersion")==2 and len(idx["manifests"])==1 and
         idx["manifests"][0]["mediaType"]==MANIFEST,"test-node-oci-ambiguous-index")
    manifest=obj(blob(root,idx["manifests"][0]).read_bytes())
    need(manifest.get("schemaVersion")==2 and manifest["config"]["mediaType"]==CONFIG,
         "test-node-oci-manifest-invalid")
    c=manifest["config"]; raw=blob(root,c).read_bytes(); config=obj(raw)
    need(config["os"]=="linux" and config["architecture"]=="amd64" and
         config["config"]["Labels"]["io.odisseu.guard.role"]=="test-same-node" and
         config["config"]["Entrypoint"]==["/app/scripts/lib/docker-scope-bootstrap"],
         "test-node-oci-role-not-isolated-native-node")
    layers=manifest["layers"]; diff=config["rootfs"]["diff_ids"]
    need(len(layers)==len(diff) and 0<len(layers)<=128 ,
         "test-node-oci-layer-set-invalid")
    target=Path(target)
    names=[]
    total=0
    with target.open("xb") as f,tarfile.open(fileobj=f,mode="w") as out:
        config_name=digest_descriptor(c)+".json"
        tar_add(out,config_name,io.BytesIO(raw),len(raw))
        for position,(desc,target_digest) in enumerate(zip(layers,diff)):
            need(isinstance(target_digest,str) and target_digest.startswith("sha256:") and
                 bool(HEX.fullmatch(target_digest[7:])) and desc["mediaType"] in {LAYER,LAYER+"+gzip"},
                 "test-node-oci-layer-encoding-invalid")
            name=f"{position:03d}-{target_digest[7:]}/layer.tar"
            src=blob(root,desc); reader=gzip.open if desc["mediaType"].endswith("+gzip") else open
            h=hashlib.sha256(); size=0
            with reader(src,"rb") as layer,tempfile.TemporaryFile(dir=target.parent) as scratch:
                while piece := layer.read(1024*1024):
                    size+=len(piece); total+=len(piece)
                    need(size<=LAYER_MAX and total<=TOTAL_MAX,"test-node-oci-unpacking-budget")
                    h.update(piece); scratch.write(piece)
                need("sha256:"+h.hexdigest()==target_digest,"test-node-oci-diff-id-mismatch")
                scratch.seek(0); tar_add(out,name,scratch,size)
            names.append(name)
        meta=json.dumps([{"Config":config_name,"RepoTags":[TAG],"Layers":names}],separators=(",",":")).encode()
        tar_add(out,"manifest.json",io.BytesIO(meta),len(meta))
    return c["digest"]
