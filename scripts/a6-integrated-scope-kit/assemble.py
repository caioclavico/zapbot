"""Build the full, still unadmitted candidate from the verified supervisor TAR."""
import hashlib
import io
import json
from pathlib import Path
import sys
import tarfile

import install_transaction as install

BASE_ARCHIVE = "544c0b38e8b5e8a9ee6067c8715f56c64398d465703db045a476f3a64a8fe299"
guarded = ("first_origin_scope_stage.py", "scope_secret_provision.py",
           "first_origin_runtime_factory.py", "create_stopped_spec.py",
           "inert_staging_boundary.py", "provisioning.json", "launcher")
installer = ("production_install.py", "install_transaction.py")

def canonical(value):
    return (json.dumps(value,sort_keys=True,indent=2)+"\n").encode()

def assemble(raw, delta):
    files = install.verify_archive(raw, BASE_ARCHIVE)
    prior = json.loads(files["DEPLOY-STATUS.json"])
    install.require(prior["productionAdmitted"] is False and prior["installOnProduction"] is False,
                    "integration-base-must-be-unadmitted")
    for name in guarded:
        files["guarded/" + name] = (delta/name).read_bytes()
    for name in installer:
        files[name] = (delta/name).read_bytes()
    files["DEPLOY-STATUS.json"] = canonical({**prior, "kind":"scope-integrated-candidate",
        "reason":"independent VM installation binding and approved 0.23.1 context absent; no production enrollment"})
    del files["MANIFEST.json"]
    manifest=canonical({"schema":1,"kind":"odisseu-a6-guarded-staging",
                        "files":{name:install.sha(raw) for name,raw in files.items()}})
    files["MANIFEST.json"]=manifest
    stream=io.BytesIO()
    with tarfile.open(fileobj=stream,mode="w",format=tarfile.USTAR_FORMAT) as out:
        for name,data in sorted(files.items()):
            m=tarfile.TarInfo(name); m.mode=0o644; m.size=len(data)
            out.addfile(m,io.BytesIO(data))
    tar=stream.getvalue()
    install.verify_archive(tar,install.sha(tar),install.sha(manifest))
    return tar,manifest

if __name__ == "__main__":
    tar,manifest=assemble(Path(sys.argv[1]).read_bytes(),Path(__file__).parent)
    dest=Path(sys.argv[2]); dest.mkdir(exist_ok=True,parents=True)
    p=dest/"odisseu-a6-scope-integrated-unadmitted.tar"
    p.write_bytes(tar)
    (dest/"KIT-MANIFEST.json").write_bytes(manifest)
    (dest/"SHA256SUMS").write_text(f"{install.sha(tar)}  {p.name}\n{install.sha(manifest)}  KIT-MANIFEST.json\n")
