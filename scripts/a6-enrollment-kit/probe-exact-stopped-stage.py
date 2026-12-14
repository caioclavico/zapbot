"""Disposable Docker only. Zero start operations. All generated IDs belong to this CI runner."""
import json,os,subprocess,sys
from pathlib import Path
from controlled_oci_import import _stage_only,ROLES
from inert_staging_boundary import register_from_stopped

assert os.environ["RUNNER_ENVIRONMENT"]=="github-hosted" and os.environ["GITHUB_REPOSITORY"]=="caioclavico/zapbot"
assert os.environ["GITHUB_REF"]=="refs/heads/ci/a6-exact-stopped-stage-20261214"
root=Path(sys.argv[1]).resolve(strict=True)
key=root/"key-fixture";key.write_bytes(bytes(32));key.chmod(0o400)
def docker(*args):
    return subprocess.check_output(["docker",*args],text=True).strip()
assert not docker("ps","-aq")
def payload(role):
    path=root/("reader" if role=="scope-reader" else "rollback")
    return (path/"role.oci.tar").open("rb"),(path/"archive-sha").read_text().strip()
verified=_stage_only({"mode":"staging-only","startsAllowed":False,"roles":{r:d for r,(_,d) in ROLES.items()}},
                     payload,lambda:True,lambda:True,root/"work")
assert not docker("ps","-aq") and not verified["containersStarted"]
active=[]
try:
    for role,name,key_role in (
            ("reader","odisseu-a6-guarded-reader-staged","scope-reader"),
            ("rollback","odisseu-a6-guarded-rollback-staged","rollback-variant")):
        b=verified["artifacts"][key_role]
        expected={"/app/data":(str(root/"data"),True),"/app/.wwebjs_auth_a6_cutover":(str(root/"auth"),True),
                  "/run/odisseu-announcer-guard":(str(root/"guard"),False)}
        if role=="reader":
            expected.update({"/run/odisseu-release-scope-reader":(str(root/"scope"),False),
                             "/run/secrets/odisseu-release-scope-reader.key":(str(key),False)})
        mounts=[]
        for dest,(src,rw) in expected.items():
            mounts+=["--mount",f"type=bind,src={src},dst={dest}"+("" if rw else ",readonly")]
        cid=docker("create","--name",name,"--network","none","--restart","no","--user","1000:1000",
                   "--security-opt","no-new-privileges","--cap-drop","ALL",*mounts,b["dockerTag"])
        active.append(cid)
        observed=register_from_stopped(role=role,target=name,pinned_container=cid,manifest_config=b,
                      mounts=expected,inspect=lambda n:json.loads(docker("inspect",n))[0],hold=lambda:True)
        assert observed["containerId"]==cid and not docker("ps","-q")
        print(json.dumps({"role":role,"manifest":observed["manifest"],"containerIdObservedInCI":True,
                          "started":False,"runtimeEnrollmentIssued":False,"network":"none","data":"empty-fixture"}),flush=True)
finally:
    for cid in active:docker("rm",cid)
