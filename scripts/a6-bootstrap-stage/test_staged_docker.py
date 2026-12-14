"""Run new entry against real Docker on the CI host; production authority is a fixture."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from unittest.mock import patch

import create_stopped_spec as spec
import staging_entry as stage
from controlled_oci_import import ROLES, _stage_only
from enrollment_profile import RELEASE, PREVIEW
from first_origin_scope_stage import WINDOW, APPROVED_TEXT

assert os.environ["RUNNER_ENVIRONMENT"]=="github-hosted"
assert os.environ["GITHUB_REPOSITORY"]=="caioclavico/zapbot"
root=Path(sys.argv[1])
catalog_file=Path(sys.argv[2])
catalog_raw=catalog_file.read_bytes()
catalog=stage.exact_catalog(catalog_raw)
assert catalog["host"]["archiveSha256"]=="98a4809ed5013578d8efb2912584ba45e2126c8f63037b46fba359f7bcdc0ba7"

def dock(*args):
    return subprocess.check_output(["docker",*args],text=True).strip()

assert not dock("ps","-aq")
dock("volume","create","odisseu-a6-cutover-data")
auth=root/"auth"
auth_dir=root/"authority-fixture";auth_dir.mkdir()
guard=root/"guard"; scope=root/"scope"; key=auth_dir/"key"
row={"Name":spec.LIVE,"Image":spec.ORIGIN,"Id":"8"*64,
     "State":{"Running":True,"Health":{"Status":"healthy"}},
     "Config":{"User":"1000:1000","Env":[]},
     "HostConfig":{"Privileged":False,"NetworkMode":"odisseu-lab"},
     "Mounts":[{"Destination":spec.DATA_MOUNT,"Name":spec.DATA_VOLUME,"Type":"volume","RW":True},
               {"Destination":spec.AUTH,"Source":str(auth),"Type":"bind","RW":True}]}
dock("network","create","odisseu-lab")
authority={"release":RELEASE,"version":"0.23.1","kitArchiveSha256":stage.CANDIDATE,"hold":True,
           "approvedTextSha256":APPROVED_TEXT,"preview":PREVIEW,"window":WINDOW,"origin":"7"*64}
created=[]
def stage_fixture(context,tx):
    p=auth_dir/"binding"
    p.write_text(json.dumps({"binding":context,"transaction":tx}))
    key.write_bytes(bytes(32));key.chmod(0o400)
    created.extend((key,p))
    def upon_failure():
        for f in created:f.unlink()
    return upon_failure

def payload(role):
    return (root/("reader" if role=="scope-reader" else "rollback")/"role.oci.tar").open("rb")
def importer(configs,working_dir):
    result=_stage_only({"mode":"staging-only","startsAllowed":False,"roles":{r:d for r,(_,d) in ROLES.items()}},
                     lambda role:(payload(role),catalog[role]["archiveSha256"]),lambda:True,lambda:True,working_dir)
    assert result["artifacts"]==configs
def run(docker,raw=catalog_raw,open_payload=payload):
    return stage.stage(docker=docker,verify_authority=lambda:authority,catalog_raw=raw,
        open_payload=open_payload,verify_baseline=lambda:row,import_verified=importer,
        provision=stage_fixture,working_dir=root/"work",transaction="5"*64)

d=stage.DockerStage()
for verb,route in [("POST","/containers/odisseu-a6-guarded-reader-staged/start"),
                   ("POST","/containers/odisseu-a6-guarded-reader-staged/exec"),
                   ("POST","/containers/odisseu-a6-node/stop"),("DELETE","/containers/odisseu-a6-node?force=false&v=false")]:
    try:d.request(verb,route)
    except ValueError as e: assert str(e)=="bootstrap-docker-operation-refused"
    else:raise AssertionError("non-staging operation was callable")
for mode in ("wrong-role","old-role","bad-catalog"):
    try:
        if mode=="wrong-role":
            run(d,open_payload=lambda r:payload("rollback-variant" if r=="scope-reader" else "scope-reader"))
        else:
            bad=json.loads(catalog_raw)
            bad["scope-reader"]["manifest"]="sha256:9453f3563d7d72f11d80196d22a0d336cd0eb0330ebeedef7bc6c38d93ac9f24" if mode=="old-role" else "sha256:"+"b"*64
            run(d,raw=json.dumps(bad).encode())
    except ValueError as e:
        assert str(e) in ("staging-oci-archive-integrity","bootstrap-role-catalog-untrusted")
        assert not created and not dock("ps","-aq")
    else:raise AssertionError("unexpected staging acceptance")
print(json.dumps({"oldOrWrongRolesRefusedBeforeWrites":True,"dockerStartExecLiveStopDeleteRefused":True}),flush=True)

try:
    with patch.object(spec,"RO_GUARD",(str(guard),spec.RO_GUARD[1])), \
         patch.object(spec,"RO_SCOPE",(str(scope),spec.RO_SCOPE[1])), \
         patch.object(spec,"RO_KEY",(str(key),spec.RO_KEY[1])):
        out=run(d)
    assert out["operationalAdmissionIssued"] is False and out["containerStarts"]==0
    assert set(out["roles"])=={"reader","rollback"}
    assert not dock("ps","-q")
    for role,result in out["roles"].items():
        info=d.inspect(result["name"])
        assert info["State"]["Pid"]==0 and info["State"]["Status"]=="created"
        assert info["Config"]["User"]=="1000:1000"
        assert all(not x["RW"] for x in info["Mounts"] if x["Destination"].startswith("/run/"))
    print(json.dumps({"realDockerCreateAndInspect":True,"exactImages":True,"containersStarted":0,
                      "productionAuthority":False,"operatorSignatureIssued":False}),flush=True)
finally:
    d.cleanup()
assert not dock("ps","-aq")
print(json.dumps({"removedOnlyTransactionContainers":True}),flush=True)
