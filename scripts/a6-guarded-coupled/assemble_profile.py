"""Assemble a check-only profile from verified artifacts of a fixed GitHub run."""
from pathlib import Path
import hashlib,json,re,sys,tarfile

ROLES=("candidate","active-replacement","rollback-variant","scope-reader")
SOURCE_REVS={
    "candidate":"e9403a04715ca3ba6e7c67be638d805b262a6c6a",
    "active-replacement":"ec0c73ed3d3ca0045322d37bc89b7b05160ea2da",
    "rollback-variant":"13dc135ad76feba54673ad77c4dd57b08cc653c6",
    "scope-reader":"1a9b9094e002ad2c2f59769bbe8cbd3545157184",
}
RELEASE=SOURCE_REVS["candidate"]

def sha(p):
    with p.open("rb") as f: return hashlib.file_digest(f,"sha256").hexdigest()

def main(path, template, dest, build, run, host_build, host_run, host_artifact):
    pins={}
    for role in ROLES:
        d=path/role
        identity=json.loads((d/"identity.json").read_text())
        assert identity["role"]==role and identity["revision"]==SOURCE_REVS[role] and identity["build"]==build
        digest=identity["manifest"]
        assert re.fullmatch(r"sha256:[a-f0-9]{64}",digest)
        sha_archive=sha(d/"node.oci.tar")
        with tarfile.open(d/"node.oci.tar","r:") as t:
            index=json.load(t.extractfile("index.json"))
            (desc,)=index["manifests"]
            assert desc["digest"]==digest
            raw=t.extractfile("blobs/sha256/"+digest[7:]).read(1<<20)
            assert len(raw)==desc["size"] and hashlib.sha256(raw).hexdigest()==digest[7:]
        pins[role]=dict(digest=digest,archiveSha256=sha_archive,releaseSha=RELEASE,buildSha=build,
                        workflowRun=run,artifactId=int((d/"artifact.id").read_text()))
    host_digest=sha(path/"host-guard-source.tar")
    pins["host"]=dict(digest="sha256:"+host_digest,archiveSha256=host_digest,releaseSha=RELEASE,
                      buildSha=host_build,workflowRun=host_run,artifactId=host_artifact)
    template=template.read_text()
    template,n=re.subn(r"^PINS = \{\}.*$","PINS = "+repr(pins),template,count=1,flags=re.MULTILINE)
    assert n==1
    dest.mkdir(exist_ok=True)
    (dest/"profile_check.py").write_text(template)
    (dest/"pinned-profile.json").write_text(json.dumps(pins,sort_keys=True,indent=2)+"\n")
    ns={};exec(compile(template,"profile_check.py","exec"),ns)
    for role,d in pins.items():
        assert ns["check_binding"](role,d)["digest"]==d["digest"]
        archive=path/"host-guard-source.tar" if role=="host" else path/role/"node.oci.tar"
        with archive.open("rb") as f:
            assert ns["verify_archive"](role,d,f)["digest"]==d["digest"]
        for changed in [dict(d,digest="sha256:"+"0"*64),{k:v for k,v in d.items() if k!="digest"},
                        *[dict(d, digest=orig) for orig in ns["FORBIDDEN"]]]:
            try: ns["check_binding"](role,changed)
            except ValueError: pass
            else: raise AssertionError("unexpected digest accepted")
        for sibling in pins:
            if role!=sibling:
                try: ns["check_binding"](role,pins[sibling])
                except ValueError: pass
                else: raise AssertionError("unexpected role substitution accepted")
    print("Verified 5 paired digests and bytes; rejected originals, lab manifests, missing and foreign-role digests.")

if __name__=="__main__":
    args=sys.argv[1:]
    main(*(Path(x) for x in args[:3]),args[3],int(args[4]),args[5],int(args[6]),int(args[7]))
