import json,os,re,shutil,subprocess,tarfile
from pathlib import Path
import oci_lab_docker_archive as bridge
import test_build_provenance as measure
import environment_acceptance as a

orig=Path("linked-device.oci.tar")
dest=Path.cwd()/"node-oci"
dest.mkdir(mode=0o700)
blobs=dest/"blobs"/"sha256"
blobs.parent.mkdir(mode=0o700); blobs.mkdir(mode=0o700)
seen=set()
with tarfile.open(orig,mode="r:") as t:
    for m in t:
        n=m.name.removeprefix("./").rstrip("/")
        if n in {"blobs","blobs/sha256"} and m.isdir(): continue
        a.need((n in {"oci-layout","index.json"} or re.fullmatch(r"blobs/sha256/[a-f0-9]{64}",n))
               and m.isfile() and n not in seen and 0<m.size<=4*1024**3,"test-linked-oci-archive-member-divergent")
        seen.add(n)
        with t.extractfile(m) as ip,(dest/n).open("xb") as out:
            shutil.copyfileobj(ip,out,1024*1024)
        (dest/n).chmod(0o600)
expected=bridge.convert(dest,"linked-device.docker.tar")
subprocess.run(["/usr/bin/docker","load","-i","linked-device.docker.tar"],check=True,stdout=subprocess.DEVNULL)
rows=json.loads(subprocess.check_output(["/usr/bin/docker","image","inspect","odisseu-a6-isolated-node:linked-device-test"]))
a.need(len(rows)==1,"test-linked-oci-import-image-ambiguous")
d=rows[0]
a.need(d["Id"]==expected and d["Architecture"]=="amd64" and d["Os"]=="linux" and
       d["Config"]["Labels"]["io.odisseu.test.wa-linked-v1"]=="required","test-linked-oci-docker-digest-divergent")
result=measure.measure(dest,expected.removeprefix("sha256:"))
a.write_new(Path("oci-config.digest"),(expected+"\n").encode())
print(json.dumps({"linkedDeviceOCI":True,"configMatchesDocker":True,"layers":len(result["layerDigests"]),"nodeStarted":False}))
