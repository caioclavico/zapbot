"""Real Docker integration using a disposable GitHub-hosted runner only."""
from copy import deepcopy
import fcntl
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tarfile
import time
from zipfile import ZipFile

import a6_node_only_executor as executor
from a6_node_only_docker import NodeDockerDriver
import a6_node_operational_registry as reg
from a6_node_transition_artifact import ARCHIVE, TAG, verify as verify_zip
from a6_node_transition_registrar import BASE, checksum
from a6_link_preflight import LIVE_VOLUME, link_preflight
from a6_post_v3_backup import digest
from a6_supervised_deploy import SUPERVISED_STEPS

NAMES = {s:"odisseu-a6-"+n for s,n in (("node","node"),("jvm","jvm"),
                                      ("rollbackNode","node-previous"),("rollbackJvm","jvm-previous"))}
NODE_BASE = "node:22.23.4-bookworm-slim@sha256:aaa4b5baf1ecff3b283486bb1f90405cdda225a3e6f79660d2c559fa510a7292"
JVM_ID = "sha256:80c8c4155210badd4abe0d8cc81e547c0e2649d1812de8173eff7a74f3ef7c9b"
LABEL = "org.opencontainers.image.revision"
WINDOW = "node-only-docker-lab-217"


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def docker(*args, get=False):
    return subprocess.run(["/usr/bin/docker",*args],check=True,text=True,
                          stdout=subprocess.PIPE if get else subprocess.DEVNULL).stdout


def command_read(args):
    require(args[0] == "docker" and args[1] in {"ps","inspect"},"lab unexpected probe")
    result = subprocess.run(["/usr/bin/docker",*args[1:]],capture_output=True,text=True,check=False)
    if result.returncode:
        print("LAB_READ_FAILED",args[1],result.stderr.strip(),flush=True)
    return result


def docker_config(zip_path):
    with ZipFile(zip_path) as bundle, bundle.open(ARCHIVE) as stream:
        docs = {}
        with tarfile.open(fileobj=stream,mode="r|gz") as tar:
            for entry in tar:
                if entry.isfile() and entry.size <= 65536:
                    docs[entry.name] = tar.extractfile(entry).read()
        manifest, = json.loads(docs["manifest.json"])
        return json.loads(docs[manifest["Config"]])["config"]


def make_fixture(s, image, node_config):
    live = s in ("node","jvm")
    scope = "node" if s.lower().endswith("node") else "jvm"
    volume = "node-lab-state" if scope=="node" else LIVE_VOLUME
    args = ["create","--name",NAMES[s],"--network","none","--read-only","--cap-drop","ALL",
            "--security-opt","no-new-privileges","--user","1000:1000",
            "--entrypoint","/bin/sh","--workdir","/app","--restart","no",
            "--health-cmd","true","--health-interval","1s","--health-timeout","1s",
            "--health-start-period","1s","--health-start-interval","1s","--health-retries","3",
            "--mount",f"type=volume,source={volume},target=/lab-state"]
    if scope == "node":
        for entry in node_config.get("Env",[]):
            args += ["--env",entry]
        for key,value in node_config["Labels"].items():
            if key not in (LABEL,"io.odisseu.artifact.scope","io.odisseu.node.base-revision"):
                args += ["--label",f"{key}={value}"]
    args += ["--label",f"{LABEL}={BASE if live else 'a'*40}"]
    docker(*args,image,"-c","trap 'exit 0' TERM INT; while :; do sleep 1 & wait $!; done")


def healthy(engine, name):
    deadline = time.monotonic()+20
    while time.monotonic()<deadline:
        if engine.inspect(name)["State"].get("Health",{}).get("Status") == "healthy":
            return
        time.sleep(.5)
    raise RuntimeError("lab fixture did not become healthy")


def fixture_data(engine, exact_jvm):
    checkpoint = {}
    manifest = {"window":WINDOW,"purpose":"generated-lab-seal"}
    def capture():
        observation={"sourceWindow":WINDOW,"sourcePlanHash":checksum(manifest),
                     "checkpointHash":checksum(checkpoint),"hold":True}
        volume, = json.loads(docker("volume","inspect",LIVE_VOLUME,get=True))
        identity={k:volume.get(k) for k in ("Name","Driver","Mountpoint","Scope","CreatedAt","Options","Labels")}
        observation["datomic"]={"name":volume["Name"],"observationHash":checksum(identity)}
        for role,name in NAMES.items():
            raw=engine.inspect(name)
            observation[role]={"id":raw["Id"],"image":raw["Image"],
               "revision":raw["Config"]["Labels"][LABEL],"running":raw["State"]["Running"],
               "state":raw["State"]["Status"],"autoRemove":raw["HostConfig"]["AutoRemove"],
               "mounts":reg.canonical_docker_mounts(raw["Mounts"])}
        return observation

    original=capture()
    if exact_jvm:
        require(original["jvm"]["image"]==JVM_ID,"lab JVM digest mismatch")
    for role in ("node","jvm"):
        require(original[role]["revision"]==BASE,"lab origin revision mismatch")
    plan = dict(windowId=WINDOW,imageSha=BASE,rollbackSha="a"*40,
                **{s+"Digest":original[s]["image"] for s in NAMES})
    proof = dict(**plan,planSha256=digest(plan),rollbackV3Aware=True)
    proof["proofSha256"]=digest(proof)
    gate = dict(windowId=WINDOW,verified=True,planSha256=proof["planSha256"],proofSha256=proof["proofSha256"])
    checkpoint.update(version=1,windowId=WINDOW,binding={**plan,"v3Protocol":"POST_V3_UPGRADE"},
        deployComplete=True,pending=None,steps=list(SUPERVISED_STEPS),lastCompleted="validate_game",blocked=[],
        postV3=dict(plan=plan,proof=proof,liveGate=gate,gateVerified=True,drained=dict(documents=[
            {"Name":"/"+NAMES[s],"Id":original[k]["id"],"Image":original[k]["image"],
             "HostConfig":{"AutoRemove":False},"Mounts":original[k]["mounts"]}
            for s,k in (("node","rollbackNode"),("jvm","rollbackJvm"))])))
    backup={"operation":"post-v3-preflight","plan":plan,"planSha256":digest(plan),"capacity":{"sufficient":True}}
    return capture,checkpoint,backup


def main(zip_path, jvm_image):
    require(os.geteuid()==0 and os.environ.get("GITHUB_ACTIONS")=="true"
            and os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted"
            and os.environ.get("ODISSEU_DISPOSABLE_DOCKER_LAB")=="1"
            and not os.environ.get("DOCKER_HOST") and not os.environ.get("DOCKER_CONTEXT"),
            "refusing non-disposable Docker host")
    require(not docker("ps","-aq",get=True).strip(),"lab daemon already contains containers")
    require(docker("image","inspect","--format","{{.Id}}",jvm_image,get=True).strip()==JVM_ID
            and docker("image","inspect","--format",'{{index .Config.Labels "org.opencontainers.image.revision"}}',jvm_image,get=True).strip()==BASE,
            "lab must receive the exact independently verified JVM")
    require(not Path("/etc/odisseu-web-deploy/release/plan.json").exists()
            and not Path("/etc/odisseu-a6").exists(),"refusing production files")
    evidence=verify_zip(zip_path,expected_changes=executor.CHANGES)
    node_config=docker_config(zip_path)
    docker("pull",NODE_BASE)
    # The old Node and both prior versions are inert fixtures; no production sessions.
    tmp=Path(os.environ["RUNNER_TEMP"])
    fixture=tmp/"Dockerfile.node-only-fixture"
    fixture.write_text("FROM "+NODE_BASE+"\nLABEL io.odisseu.lab.origin=fixture\n")
    docker("build","--network","none","-t","node-only-lab-origin","-f",str(fixture),str(tmp/"lab-empty"))
    for role in NAMES:
        image = jvm_image if role=="jvm" else (
                 "node-only-lab-origin" if role=="node" else NODE_BASE)
        make_fixture(role,image,node_config)
    for m in reg.SCOPE_MOUNTS:
        p=Path(m["Source"])
        require(not p.exists(),"lab socket path already present")
        if m["RW"]:
            p.mkdir(mode=0o700)
        else:
            p.parent.mkdir(mode=0o700,exist_ok=False)
            p.write_bytes(os.urandom(32))
            p.chmod(0o400)
        os.chown(p,1000,1000)
    engine=runpy.run_path(str(Path(__file__).with_name("deploy-service.py")))["Engine"]()
    # Exercise preflight against terminal rollback containers, not never-started
    # placeholders without the Docker State.Health fields.
    for role in ("rollbackNode","rollbackJvm"):
        docker("start",NAMES[role])
        healthy(engine,NAMES[role])
        docker("stop","--time","1",NAMES[role])
    for role in ("node","jvm"):
        docker("start",NAMES[role])
        healthy(engine,NAMES[role])
    with (tmp/"node-only-lab.lock").open("xb") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        run_locked_lab(engine,zip_path,evidence,held=lambda:not lock.closed)


def run_locked_lab(engine, zip_path, evidence, held):
    capture,checkpoint,backup=fixture_data(engine,True)
    origin=capture()
    official=link_preflight(command_read,["docker"],checkpoint,lock_verified=held(),hold_value="true")
    print("LAB_ORIGIN_PREFLIGHT",official["state"],official["blocked"],flush=True)
    if official["state"] != "baseline-verified":
        from a6_link_preflight import _registered, _terminal, _mounts
        print("LAB_FIXTURE_DIAGNOSTICS", _terminal(checkpoint),
             {role: (_registered(checkpoint,role) is not None, bool(_mounts(origin[role]["mounts"]))) for role in ("node","jvm")},
             docker("ps","-a","--filter","volume="+LIVE_VOLUME,"--format","{{.Names}} {{.State}}",get=True),flush=True)
    # Only HOLD, journal and backup evidence are fixture-scoped. The published
    # candidate pair is measured by the same image verifier as on the host.
    gate=executor.preflight(before=origin,report=official,backup=backup,official_images=executor._images(),
                            evidence=evidence,held=held)
    now=int(time.time())
    auth=reg.authorization_fields(before=origin,artifact=evidence,transaction="a"*48,issued_at=now,expires_at=now+300)
    # No signature accepted by any operational key. This comparator exists
    # only inside the hosted-runner lab and neither auth nor evidence leaves it.
    signature=b"X"*64
    def verify(raw,sig):
        return raw==reg._bytes(auth) and sig==signature
    d=NodeDockerDriver(engine,transaction=auth["transaction"],
                       assert_authorized=lambda: require(capture()==origin,"lab origin changed"))
    class Adapter:
        def check_origin(self, snapshot):
            result=d.check_origin(snapshot)
            print("LAB_DRIVER_ORIGIN",result, "LOCK",held(),flush=True)
            return result
        def import_node(self, image):return d.import_node(zip_path,image)
        def replace_node(self,*args):return d.replace_node(*args)
    def holders():
        ok=executor._same_datomic_holders()
        print("LAB_HOLDER_CHECK",ok,
              repr(docker("ps","-a","--filter","volume="+LIVE_VOLUME,
                   "--format","{{.Names}}\t{{.State}}",get=True)),flush=True)
        return ok

    require(docker("image","ls","--quiet",TAG,get=True).strip()=="","candidate already loaded")
    def observe():
        record=capture()
        print("LAB_OBS",checksum(record), {k:record[k]["state"] for k in NAMES},
              "changed", [k for k in origin if origin[k]!=record[k]],flush=True)
        return record
    record=executor._transition(before=origin,gate=gate,evidence=evidence,authorization=auth,signature=signature,
      verify=verify,clock=lambda:int(time.time()),held=held,read=observe,
      holders=holders,driver=Adapter(),reserve=lambda *_:None,persist=lambda doc:doc)
    observed=capture()
    require(record["fullDeployAuthorized"] is False and observed["node"]["image"]==executor.BUILD
            and record["authorization"]["nodeImageSha"]==executor.OVERLAY
            and record["authorization"]["jvmImageSha"]==BASE,"lab mixed registration invalid")
    require(all(observed[k]==origin[k] for k in reg.PROTECTED),"lab protected state changed")
    require(engine.inspect(d.saved)["Id"]==origin["node"]["id"] and
            engine.inspect(d.saved)["State"]["Running"] is False,"lab old Node not retained")
    legacy=link_preflight(command_read,["docker"],checkpoint,lock_verified=held(),hold_value="true")
    require(legacy["blocked"]==["digest_mismatch"],"legacy check accepted the mixed digest")
    for key,field,value in (("node","image","sha256:"+"d"*64),("jvm","image","sha256:"+"d"*64),
                           ("datomic","observationHash","d"*64),("rollbackNode","id","d"*64),
                           ("rollbackJvm","id","d"*64)):
        drift=deepcopy(observed); drift[key][field]=value
        try:
            reg.verify_observed_registration(before=origin,observed=drift,artifact=evidence,
                     authorization=auth,signature=signature,verify_operator_signature=verify,
                     clock=lambda:int(time.time()))
        except ValueError as exc:
            reason="node-transition-observed-node-mismatch" if key=="node" else "node-transition-protected-drift:"+key
            require(str(exc)==reason,"lab unexpected rejection: "+str(exc))
            print("LAB_REFUSED",key,flush=True)
        else:
            raise RuntimeError("lab accepted drift: "+key)
    print("LAB_SWAP_OK_EXACT_NODE",observed["node"]["image"],"EXACT_JVM",observed["jvm"]["image"],flush=True)


if __name__=="__main__":
    main(Path(sys.argv[1]),sys.argv[2])
