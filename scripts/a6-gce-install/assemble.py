"""Build the full, still unadmitted candidate from the verified supervisor TAR."""
import io
import json
from pathlib import Path
import sys
import tarfile

import install_transaction as install

BASE_ARCHIVE = "544c0b38e8b5e8a9ee6067c8715f56c64398d465703db045a476f3a64a8fe299"
guarded = ("first_origin_scope_stage.py", "scope_secret_provision.py",
           "first_origin_runtime_factory.py", "create_stopped_spec.py",
           "inert_staging_boundary.py", "provisioning.json", "launcher", "enrollment_profile.py")
installer = ("production_install.py", "install_transaction.py", "recover_install.py", "opener_registration.py", "gce_identity.py")

def canonical(value):
    return (json.dumps(value,sort_keys=True,indent=2)+"\n").encode()

def encode_tar(files):
    stream=io.BytesIO()
    with tarfile.open(fileobj=stream,mode="w",format=tarfile.USTAR_FORMAT) as out:
        for name,data in sorted(files.items()):
            m=tarfile.TarInfo(name); m.mode=0o644; m.size=len(data)
            out.addfile(m,io.BytesIO(data))
    return stream.getvalue()


def host_members(files):
    # Exclude only the role index which will contain the hash of this archive.
    return {name:value for name,value in files.items()
            if name.startswith("guarded/") and name!="guarded/operational-role-candidate.json"
            or name in installer}


def assemble(raw, delta):
    files = install.verify_archive(raw, BASE_ARCHIVE)
    prior = json.loads(files["DEPLOY-STATUS.json"])
    install.require(prior["productionAdmitted"] is False and prior["installOnProduction"] is False,
                    "integration-base-must-be-unadmitted")
    for name in guarded:
        files["guarded/" + name] = (delta/name).read_bytes()
    for name in installer:
        files[name] = (delta/name).read_bytes()
    artifact=encode_tar(host_members(files))
    files["evidence/native-host-integrated-source.tar"]=artifact
    catalog=install.decode(files["guarded/operational-role-candidate.json"])
    digest=install.sha(artifact)
    catalog["host"]={"manifest":"sha256:"+digest,"archiveSha256":digest}
    files["guarded/operational-role-candidate.json"]=canonical(catalog)
    files["DEPLOY-STATUS.json"] = canonical({**prior, "kind":"scope-integrated-candidate",
        "reason":"independent VM installation binding and approved 0.23.1 context absent; no production enrollment"})
    del files["MANIFEST.json"]
    manifest=canonical({"schema":1,"kind":"odisseu-a6-guarded-staging",
                        "files":{name:install.sha(raw) for name,raw in files.items()}})
    files["MANIFEST.json"]=manifest
    tar=encode_tar(files)
    install.verify_archive(tar,install.sha(tar),install.sha(manifest))
    return tar,manifest

if __name__ == "__main__":
    tar,manifest=assemble(Path(sys.argv[1]).read_bytes(),Path(__file__).parent)
    dest=Path(sys.argv[2]); dest.mkdir(exist_ok=True,parents=True)
    p=dest/"odisseu-a6-scope-integrated-unadmitted.tar"
    p.write_bytes(tar)
    (dest/"KIT-MANIFEST.json").write_bytes(manifest)
    files=install.verify_archive(tar,install.sha(tar),install.sha(manifest))
    (dest/"host-native-source.tar").write_bytes(files["evidence/native-host-integrated-source.tar"])
    (dest/"ROLE-BINDINGS.json").write_bytes(files["guarded/operational-role-candidate.json"])
    (dest/"SHA256SUMS").write_text(f"{install.sha(tar)}  {p.name}\n{install.sha(manifest)}  KIT-MANIFEST.json\n{install.sha((dest/'host-native-source.tar').read_bytes())}  host-native-source.tar\n{install.sha((dest/'ROLE-BINDINGS.json').read_bytes())}  ROLE-BINDINGS.json\n")
