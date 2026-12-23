"""Project the verified amd64 JVM role from a genuine local fixture archive.

No Docker or signing calls. Exact OCI manifest/config/layer bytes are carried,
while the closed single-role index is newly encoded. Source nested index is
recorded separately; it is never equated to the projected config or Docker ID.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tarfile

ROLE="docker.io/library/odisseu-a6-test-fixture:20261216-clean"
IDX="application/vnd.oci.image.index.v1+json"
MF="application/vnd.oci.image.manifest.v1+json"
CFG="application/vnd.oci.image.config.v1+json"
LAYER={"application/vnd.oci.image.layer.v1.tar","application/vnd.oci.image.layer.v1.tar+gzip",
       "application/vnd.oci.image.layer.v1.tar+zstd"}
HEX=re.compile(r"[0-9a-f]{64}\Z")
META=524288


def need(state,why):
    if not state:
        raise ValueError(why)


def encode(data):
    return (json.dumps(data,sort_keys=True,separators=(",",":"))+"\n").encode()


def obj(raw):
    def unique(items):
        d=dict(items)
        need(len(d)==len(items),"fixture-projection-duplicate-json-key")
        return d
    d=json.loads(raw,object_pairs_hook=unique)
    need(type(d) is dict,"fixture-projection-object-required")
    return d


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def get_digest(d, media, extras=()):
    need(type(d) is dict and {"mediaType","digest","size"} <= set(d) <=
         {"mediaType","digest","size",*extras} and d["mediaType"] in media and
         type(d["size"]) is int and 0<d["size"]<=16*1024**3 and
         type(d["digest"]) is str and d["digest"].startswith("sha256:") and
         HEX.fullmatch(d["digest"][7:]),"fixture-projection-descriptor")
    return d["digest"][7:]


def signature(st):
    return st.st_dev,st.st_ino,st.st_size,st.st_ctime_ns


def project(archive,output,expected_archive,expected_role):
    need(HEX.fullmatch(expected_archive) and HEX.fullmatch(expected_role),
         "fixture-projection-missing-observed-digests")
    need(not os.path.lexists(output),"fixture-projection-output-exists")
    f=os.open(archive,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC)
    with os.fdopen(f,"rb") as stream:
        file_state=os.fstat(f)
        need(stat.S_ISREG(file_state.st_mode),"fixture-projection-archive-not-regular")
        h=hashlib.sha256()
        while data:=stream.read(1024*1024):
            h.update(data)
        need(h.hexdigest()==expected_archive,"fixture-projection-archive-digest-divergent")
        stream.seek(0)
        with tarfile.open(fileobj=stream,mode="r:gz") as tar:
            inventory={}
            for member in tar:
                need(member.name not in inventory,"fixture-projection-duplicate-member")
                inventory[member.name]=member
            def metadata(name,size=None,digest=None):
                entry=inventory[name]
                need(entry.isfile() and 0<entry.size<=META and (size is None or entry.size==size),
                     "fixture-projection-metadata-size")
                with tar.extractfile(entry) as item:
                    raw=item.read(META+1)
                need(len(raw)==entry.size and (digest is None or sha(raw)==digest),
                     "fixture-projection-metadata-digest")
                return raw
            def blob(d,media,extras=()):
                h=get_digest(d,media,extras)
                raw=metadata("blobs/sha256/"+h,d["size"],h)
                return raw,obj(raw)
            need(obj(metadata("oci-layout"))=={"imageLayoutVersion":"1.0.0"},
                 "fixture-projection-layout-version")
            src_index=metadata("index.json")
            outer=obj(src_index)
            need(outer["schemaVersion"]==2 and outer["mediaType"]==IDX and type(outer["manifests"]) is list,
                 "fixture-projection-source-index")
            found=[d for d in outer["manifests"] if d.get("annotations",{}).get("io.containerd.image.name")==ROLE]
            need(len(found)==1 and get_digest(found[0],{IDX},("annotations",))==expected_role,
                 "fixture-projection-fixture-role-selection")
            _,nest=blob(found[0],{IDX},("annotations",))
            need(set(nest)=={"schemaVersion","mediaType","manifests"} and
                 nest["schemaVersion"]==2 and nest["mediaType"]==IDX,
                 "fixture-projection-nested-index")
            platform={"os":"linux","architecture":"amd64"}
            selected=[d for d in nest["manifests"] if d.get("platform")==platform]
            need(len(selected)==1,"fixture-projection-ambiguous-platform")
            desc=selected[0]
            raw_m,manifest=blob(desc,{MF},("platform",))
            need(set(manifest)=={"schemaVersion","mediaType","config","layers"} and
                 manifest["schemaVersion"]==2 and manifest["mediaType"]==MF,
                 "fixture-projection-manifest-shape")
            raw_c,config=blob(manifest["config"],{CFG})
            need({k:config[k] for k in platform}==platform and
                 config["config"]["Labels"]["org.odisseu.environment"]=="test",
                 "fixture-projection-not-isolated-jvm-config")
            layers=manifest["layers"]
            need(type(layers) is list and 0<len(layers)<=128,"fixture-projection-layer-count")
            digests=[get_digest(d,LAYER) for d in layers]
            need(len(set(digests))==len(digests),"fixture-projection-layer-alias")
            for d,digest in zip(layers,digests):
                metadata_row=inventory["blobs/sha256/"+digest]
                need(metadata_row.isfile() and metadata_row.size==d["size"],"fixture-projection-layer-size")
            image_root=output/"blobs"/"sha256"
            output.mkdir(mode=0o700)
            image_root.parent.mkdir(mode=0o700)
            image_root.mkdir(mode=0o700)
            def write(name,content):
                dest=output/name
                with os.fdopen(os.open(dest,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600),"wb") as f:
                    f.write(content)
            write("oci-layout",encode({"imageLayoutVersion":"1.0.0"}))
            index=encode({"schemaVersion":2,"mediaType":IDX,"manifests":[desc]})
            write("index.json",index)
            write("blobs/sha256/"+sha(raw_m),raw_m)
            write("blobs/sha256/"+sha(raw_c),raw_c)
            # Iterate by archive offset to avoid repeated decompression.
            for digest in sorted(digests,key=lambda h:inventory["blobs/sha256/"+h].offset_data):
                name="blobs/sha256/"+digest
                member=inventory[name]
                h=hashlib.sha256(); count=0
                f=os.open(output/name,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600)
                with os.fdopen(f,"wb") as dest, tar.extractfile(member) as inp:
                    while chunk:=inp.read(1024*1024):
                        dest.write(chunk)
                        h.update(chunk)
                        count+=len(chunk)
                need(count==member.size and h.hexdigest()==digest,"fixture-projection-layer-digest")
        need(signature(archive.lstat())==signature(os.fstat(stream.fileno()))==signature(file_state),
             "fixture-projection-archive-changed")
    return {"role":ROLE,"sourceArchiveSha256":expected_archive,"sourceOuterIndexSha256":sha(src_index),
            "sourceNestedIndexDigest":"sha256:"+expected_role,"projectedIndexSha256":sha(index),
            "manifestDigest":"sha256:"+sha(raw_m),"configDigest":"sha256:"+sha(raw_c),"layerCount":len(digests),
            "runtimeIdEqualityClaimed":False}


if __name__=="__main__":
    args=argparse.ArgumentParser()
    args.add_argument("archive",type=Path)
    args.add_argument("output",type=Path)
    args.add_argument("--archive-sha256",required=True)
    args.add_argument("--role-index-sha256",required=True)
    p=args.parse_args()
    print(encode(project(p.archive,p.output,p.archive_sha256,p.role_index_sha256)).decode(),end="")
