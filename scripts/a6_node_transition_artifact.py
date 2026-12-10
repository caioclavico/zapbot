"""Authenticate an isolated Node preparation artifact without importing it."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import tarfile
from zipfile import ZipFile

from a6_node_transition_registrar import BASE, PINS, need

RUN_ARTIFACT_ID = 16388406820
ZIP_SHA256 = "28177d7d26e8e46bd0d582a4f1cce6004c468ef2c26481c01a54fd303eb0223a"
OVERLAY = "7c19c90f0cbd48f50b4efb005d35358798147866"
ARCHIVE = "node-preparation-only.tar.gz"
TAG = "odisseu-node-scope-preparation:isolated"
FILES = ("node-source.json", "node-image-id.txt", ARCHIVE)


def stream_hash(f):
    d=hashlib.sha256()
    while b:=f.read(1024*1024):
        d.update(b)
    return d.hexdigest()


def small(z,name,limit):
    need(0<z.getinfo(name).file_size<=limit,"node-artifact-metadata-invalid")
    return z.read(name)


def verify(path, *, expected_changes):
    """Legacy pinned archive; all defaults remain on this pre-existing path."""
    return _verify(path, expected_changes=expected_changes, zip_sha=ZIP_SHA256, overlay=OVERLAY)


def _verify(path, *, expected_changes, zip_sha, overlay, pin=None):
    """Verify exact externally pinned ZIP and compare the OCI chain offline."""
    path=Path(path)
    need(path.is_file() and not path.is_symlink() and
         0<path.stat().st_size<=850*1024*1024,"node-artifact-size-invalid")
    with path.open("rb") as f:
        need(stream_hash(f)==zip_sha,"node-artifact-github-digest-mismatch")
        f.seek(0)
        with ZipFile(f) as z:
            need(sorted(z.namelist())==sorted([*FILES,"SHA256SUMS"]),"node-artifact-shape-invalid")
            need(0<z.getinfo(ARCHIVE).file_size<=850*1024*1024,"node-image-archive-size-invalid")
            source_raw=small(z,"node-source.json",8192)
            node_raw=small(z,"node-image-id.txt",100)
            source=json.loads(source_raw)
            need(type(expected_changes) is dict and set(expected_changes)==PINS and
                 all(isinstance(v,str) and re.fullmatch(r"[0-9a-f]{64}",v) for v in expected_changes.values()),
                 "node-expected-source-invalid")
            need(source=={"purpose":"odisseu-node-scope-transition-build-only","baseRevision":BASE,
                "overlayRevision":overlay,"changes":expected_changes,
                "buildOnly":True,"productionChanged":False} and source.get("buildOnly") is True
                and source.get("productionChanged") is False,"node-artifact-source-mismatch")
            node=node_raw.decode("ascii").strip()
            need(re.fullmatch(r"sha256:[0-9a-f]{64}",node),"node-artifact-image-id-invalid")
            with z.open(ARCHIVE) as a:
                archive_hash=stream_hash(a)
            sums={name:hashlib.sha256(value).hexdigest()
                  for name,value in (("node-source.json",source_raw),("node-image-id.txt",node_raw))}
            sums[ARCHIVE]=archive_hash
            need(small(z,"SHA256SUMS",1024).decode("ascii").splitlines()==
                 [f"{sums[name]}  {name}" for name in FILES],"node-artifact-inner-digest-mismatch")
            documents={}
            with z.open(ARCHIVE) as a, tarfile.open(fileobj=a,mode="r|gz") as tar:
                for m in tar:
                    keep=m.name in {"manifest.json","index.json"} or (
                        re.fullmatch(r"blobs/sha256/[0-9a-f]{64}",m.name) and 0<m.size<=65536)
                    if not keep:
                        continue
                    need(m.isfile() and 0<m.size<=65536 and m.name not in documents
                         and len(documents)<128,"node-image-metadata-invalid")
                    part=tar.extractfile(m)
                    need(part is not None,"node-image-metadata-invalid")
                    documents[m.name]=part.read()

            def get_doc(name):
                need(name in documents,"node-image-metadata-missing")
                return json.loads(documents[name])

            def blob(desc):
                d=desc.get("digest")
                need(isinstance(d,str) and re.fullmatch(r"sha256:[0-9a-f]{64}",d),
                     "node-image-oci-digest-invalid")
                name="blobs/sha256/"+d[7:]
                raw=documents.get(name)
                need(raw is not None and len(raw)==desc.get("size") and hashlib.sha256(raw).hexdigest()==d[7:],
                     "node-image-oci-digest-mismatch")
                return name,json.loads(raw)

            # New Docker versions report the OCI index ID, not the config ID.
            outer=get_doc("index.json").get("manifests")
            need(type(outer) is list and len(outer)==1 and outer[0].get("digest")==node
                 and outer[0].get("annotations",{}).get("io.containerd.image.name")=="docker.io/library/"+TAG,
                 "node-image-index-mismatch")
            _, idx=blob(outer[0])
            platforms=[d for d in idx.get("manifests",[]) if d.get("platform")=={"os":"linux","architecture":"amd64"}]
            need(len(platforms)==1,"node-image-platform-ambiguous")
            _, platform=blob(platforms[0])
            cfg_name,config=blob(platform["config"])
            manifest=get_doc("manifest.json")
            need(type(manifest) is list and len(manifest)==1 and manifest[0].get("Config")==cfg_name
                 and manifest[0].get("RepoTags")==[TAG],"node-image-manifest-mismatch")
            labels=config["config"]["Labels"]
            need(config["architecture"]=="amd64" and config["os"]=="linux" and
                 config["config"]["User"]=="1000:1000" and
                 labels.get("org.opencontainers.image.revision")==overlay and
                 labels.get("io.odisseu.node.base-revision")==BASE and
                 labels.get("io.odisseu.artifact.scope")=="node-preparation-only",
                 "node-image-labels-mismatch")
            if pin is not None:
                need(node==pin["imageId"] and archive_hash==pin["archiveTarSha256"]
                     and platform["config"]["digest"]==pin["configDigest"],
                     "node-image-preparation-pin-mismatch")
    evidence = {"scope":"node-preparation-only","baseRevision":BASE,"overlayRevision":overlay,
                "imageId":node,"archiveSha256":zip_sha,"changes":expected_changes}
    return evidence if pin is None else {**evidence, **pin}


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("artifact",type=Path)
    p.add_argument("expected_source",type=Path)
    args=p.parse_args()
    expected=json.loads(args.expected_source.read_text())["changes"]
    print(json.dumps(verify(args.artifact,expected_changes=expected),sort_keys=True))
