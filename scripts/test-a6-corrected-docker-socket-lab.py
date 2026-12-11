"""Disposable GitHub Linux runner only. No operational signer, VM or transport."""
from contextlib import contextmanager
from copy import deepcopy
import json
import os
from pathlib import Path
import runpy
import shutil
from subprocess import run as run_docker, PIPE, DEVNULL
import sys
import time
from zipfile import ZipFile

import a6_link_announcement_scope_ec0c73e as scope
import a6_node_operational_registry as reg
import a6_node_transition_artifact as artifact
import a6_preparation_corrected_host as host
import a6_preparation_corrected_transition as transition

NODE = r"""
const assert = require('node:assert/strict'), fs = require('node:fs');
const main = fs.readFileSync('/app/target/main.js','utf8');
assert.match(main,/zapbot\.core\.release_membership\s*=/);
assert.match(main,/release_membership\.activeAnnouncementGroupsInPage/);
const member = require('/app/scripts/lib/release-group-membership.cjs');
const scope = require('/app/scripts/lib/a6-link-announcement-scope.cjs');
Date.now = () => Number(process.env.LAB_EPOCH)*1000;
global.window = {Store:{Chat:[
  {id:{_serialized:'11111@g.us'},groupMetadata:{isMember:true}},
  {id:{_serialized:'22222@g.us'},groupMetadata:{isMember:true}},
  {id:{_serialized:'33333@g.us'},groupMetadata:{isMember:false}}
]}};
assert.ok(scope.startFromEnv({env:process.env,isReady:()=>true,
  getGroups:member.activeAnnouncementGroupsInPage}));
setInterval(()=>{},1000);
"""

def docker(*args, **kw):
    return run_docker(["docker","--host=unix:///var/run/docker.sock",*args], check=True, stdout=PIPE, **kw).stdout.decode().strip()

@contextmanager
def rejects():
    try:
        yield
    except ValueError:
        return
    raise AssertionError("negative case unexpectedly accepted")

def main(archive, temp):
    if (os.geteuid()!=0 or sys.platform!="linux" or os.environ.get("RUNNER_ENVIRONMENT")!="github-hosted"
          or os.environ.get("GITHUB_ACTIONS")!="true" or docker("ps","-aq")):
        raise RuntimeError("requires a disposable empty GitHub-hosted Linux runner")
    pinned=transition.verify_pinned_archive(archive)
    wrong=temp/"wrong.zip"
    with wrong.open("wb") as f:
        f.truncate(transition.SIZE)
    with rejects():
        transition.verify_pinned_archive(wrong)
    wrong.unlink()
    with ZipFile(archive) as z, z.open(artifact.ARCHIVE) as f, (temp/"node.tar.gz").open("wb") as target:
        shutil.copyfileobj(f,target)
    docker("image","load","-i",str(temp/"node.tar.gz"))
    def inspect(ref):
        return json.loads(docker("image","inspect",ref))[0]
    observed=inspect(transition.IMAGE)
    transition._cached(observed)
    assert inspect(artifact.TAG)["Id"] == transition.IMAGE
    with rejects():
        transition._cached({**observed,"Id":"sha256:"+"0"*64})
    print("PASS pinned archive, OCI cache by ID and tag, divergent ZIP and ID refused",flush=True)
    fd=runpy.run_path(str(Path(__file__).with_name("test-a6-preparation-corrected-transition.py")))["CorrectedPreparation"]
    fixture=fd()
    fixture.setUp()
    name="a6-corrected-scope-lab"
    try:
        for p in (host.SOCKET.parent,host.KEY.parent):
            p.mkdir(mode=0o700)
        os.chown(host.SOCKET.parent,1000,1000)
        fdkey=os.open(host.KEY,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o400)
        with os.fdopen(fdkey,"wb") as f:
            f.write(os.urandom(32))
            os.fchown(f.fileno(),1000,1000)
        key=host._key_identity()
        env={
            "LAB_EPOCH":str(fixture.now),
            "ODISSEU_LINK_SCOPE_SOCKET":str(host.SOCKET),
            "ODISSEU_LINK_SCOPE_KEY_FILE":reg.SCOPE_MOUNTS[1]["Destination"],
            "ODISSEU_LINK_SCOPE_SOURCE_WINDOW":fixture.before["sourceWindow"],
            "ODISSEU_LINK_SCOPE_SOURCE_PLAN_HASH":fixture.before["sourcePlanHash"],
        }
        def start():
            args=[v for k,value in env.items() for v in ("--env",k+"="+value)]
            mounts=[v for m in reg.SCOPE_MOUNTS for v in ("--volume",f"{m['Source']}:{m['Destination']}:{m['Mode']}")]
            docker("run","-d","--pull=never","--name",name,"--network=none","--read-only",
                   "--cap-drop=ALL","--security-opt=no-new-privileges","--entrypoint=node",*mounts,*args,
                   transition.IMAGE,"-e",NODE)
            for _ in range(80):
                if host.SOCKET.is_socket() and host.SOCKET.stat().st_mode & 0o777 == 0o600:
                    break
                time.sleep(.25)
            c=json.loads(docker("inspect",name))[0]
            assert c["State"]["Running"] and c["Image"]==transition.IMAGE
            assert c["HostConfig"]["NetworkMode"]=="none" and not c["HostConfig"]["AutoRemove"]
            expected=sorted((m["Source"],m["Destination"],m["RW"],m["Propagation"]) for m in reg.SCOPE_MOUNTS)
            actual=sorted((m["Source"],m["Destination"],m["RW"],m["Propagation"]) for m in c["Mounts"])
            assert expected==actual and host._key_identity()==key
        start()
        adapter=host._Driver(None,transaction="d"*48,assert_authorized=lambda:None)
        adapter._before_replacement()
        with rejects():
            adapter._after_old_stopped()
        # Only the disposable lab container. SIGKILL leaves the Unix pathname.
        docker("kill",name)
        assert host.SOCKET.is_socket() and not host._listener()
        adapter._after_old_stopped()
        assert not host.SOCKET.exists()
        docker("rename",name,name+"-retained")
        start()
        assert adapter.verify_new_socket()
        print("PASS real UID/modes, exact binds, live socket refused cleanup, stale socket replaced",flush=True)
        model=fixture.run_model(read_artifact=lambda:pinned,inspect_image=inspect)
        args=fixture.for_body(model)
        reads=[]
        def reader(**override):
            kw=dict(read_plan=args["read_plan"],socket_path=host.SOCKET,key_path=host.KEY,
                    health_raw=fixture.raw,health_bundle=fixture.bundle,coordinator_uid=1000,
                    clock=lambda:fixture.now,attest=fixture.attest)
            return scope._reader(**{**kw,**override})
        probe=reader()
        def capture():
            reads.append(tuple(probe()))
            return list(reads[-1])
        body=transition.unsigned_body(read_scope=capture,**args)
        assert len(reads)==2 and reads[0]==reads[1] and len(reads[0])==2
        assert body["origin"]["nodeDigest"]==transition.IMAGE and body["expiresAt"]-body["checkedAt"]==35
        assert b"@g.us" not in reg._bytes(body) and "signature" not in body
        assert tuple(reg._bytes(row) for row in fixture.old)==fixture.old_bytes
        for overrides in ({"health_bundle":object()},{"clock":lambda:fixture.now+600},{"coordinator_uid":1001}):
            with rejects():
                transition.unsigned_body(read_scope=reader(**overrides),**args)
        bad=deepcopy(args["read_chain"]())
        bad["record"]["observedNodeHash"]="0"*64
        with rejects():
            transition.unsigned_body(read_scope=capture,**{**args,"read_chain":lambda:bad})
        assert len(reads)==2
        with rejects():
            fixture.run_model()
        print("PASS two authenticated matching reads, two reconciliations, unsigned 35s body without IDs; stale health, wrong proof/peer/record and replay refused",flush=True)
    finally:
        for container in (name,name+"-retained"):
            run_docker(["docker","--host=unix:///var/run/docker.sock","rm","-f",container],
                           check=False,stdout=DEVNULL,stderr=DEVNULL)
        fixture.doCleanups()

if __name__=="__main__":
    main(Path(sys.argv[1]),Path(sys.argv[2]))
