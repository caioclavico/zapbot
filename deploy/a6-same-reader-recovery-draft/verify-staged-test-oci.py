import json,os,re,shutil,subprocess,tarfile
from pathlib import Path
import test_build_provenance as prov

# Materialize only the allowed OCI data names; macOS libarchive may add
# AppleDouble entries. Never extract paths or metadata supplied by the tar.
root=Path.cwd()/"node-oci-clean"
root.mkdir(mode=0o700)
blobs=root/"blobs"/"sha256"
blobs.parent.mkdir(mode=0o700); blobs.mkdir(mode=0o700)
seen=set()
with tarfile.open("node.oci.tar",mode="r:") as tar:
    for m in tar:
        n=m.name.removeprefix("./")
        permitted=n in {"oci-layout","index.json"} or re.fullmatch(r"blobs/sha256/[0-9a-f]{64}",n)
        if not permitted:
            if m.isdir() and n.rstrip("/") in {"blobs","blobs/sha256"}: continue
            if n.rsplit("/",1)[-1].startswith("._") and m.isfile(): continue
            raise ValueError("test-oci-archive-unexpected-member")
        if not m.isfile() or n in seen or m.size<=0 or m.size>4*1024**3:
            raise ValueError("test-oci-archive-member-invalid")
        seen.add(n)
        with tar.extractfile(m) as inp,(root/n).open("xb") as out:
            shutil.copyfileobj(inp,out,1024*1024)
        (root/n).chmod(0o600)
cfg=Path("oci-config.digest").read_text().strip()
docker=json.loads(subprocess.check_output(["/usr/bin/docker","image","inspect","odisseu-a6-isolated-node:scope-fd-test"]))[0]
assert docker["Id"]==cfg and docker["Os"]=="linux" and docker["Architecture"]=="amd64","test-oci-image-config-not-matching"
assert docker["Config"]["Labels"]["io.odisseu.guard.role"]=="test-same-node","test-oci-image-role-divergent"
result=prov.measure(root,cfg.removeprefix("sha256:"))
print(json.dumps({"ociBlobGraphVerified":True,"configMatchesDocker":True,"layerCount":len(result["layerDigests"]),"nodeEnrolled":False,"nodeStarted":False}))
