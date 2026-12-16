"""Create at most one networkless stopped rollback for a signed test OCI role."""
from pathlib import Path
import json
import os
import subprocess

import environment_acceptance as a
import environment_rollback_binding_recipes as role
import origin_readback_adapter as native

DOCKER=("/usr/bin/docker","--host","unix:///run/docker.sock")
NAME=role.ROLLBACK_NAME.removeprefix("/")


def capture(expected_node,roles_raw,roles_sig,*,allow_create=False):
    _,_,host,enroll_hash=a.enrollment()
    ident=a.sha(a.enc(host))
    issuer=a.private(a.AUTH/"issuer.pub",4096)
    root_trust=a.obj(a.private(a.AUTH/"trust.json"))
    a.need(a.sha(issuer)==root_trust["issuerPublicSha256"],"test-rollback-issuer-divergent")
    a.verify_signature(roles_raw,roles_sig,issuer)
    doc=a.obj(roles_raw)
    a.need(os.geteuid()==0 and doc["kind"]=="TEST_ORIGIN_OCI_ROLES_V1" and
           doc["environment"]=="test" and doc["environmentId"]==ident and
           doc["enrollmentSha256"]==enroll_hash and
           a.HEX.fullmatch(expected_node),"test-rollback-fixture-host-divergent")
    current=native.inspect_lab_node(expected_node)
    a.need(current["State"]["Pid"]==0 and current["State"]["Status"]=="created" and
           current["Config"]["Labels"].get("odisseu.environment.test")==ident and
           current["Image"]==doc["roles"]["node"]["configDigest"],
           "test-rollback-fixture-node-divergent")
    artifact=doc["roles"]["rollback"]["configDigest"]
    a.need(artifact!=current["Image"],"test-rollback-cannot-alias-live-image")
    image=json.loads(subprocess.run([*DOCKER,"image","inspect",artifact],
                                  capture_output=True,timeout=12,check=True).stdout)
    a.need(len(image)==1 and image[0]["Id"]==artifact and
           image[0]["Config"]["Labels"]["io.odisseu.guard.role"]=="test-same-node",
           "test-rollback-fixture-image-not-local")
    existing=subprocess.run([*DOCKER,"inspect","--type=container",NAME],
                            capture_output=True,timeout=12)
    if existing.returncode:
        a.need(allow_create is True and b"No such" in existing.stderr,
               "test-rollback-fixture-no-exact-stopped-object")
        a.need(not subprocess.run([*DOCKER,"ps","-q"],check=True,capture_output=True,timeout=12).stdout.split(),
               "test-rollback-fixture-live-container-present")
        subprocess.run([*DOCKER,"create","--name",NAME,"--network","none","--user","1000:1000",
                        "--read-only","--cap-drop","ALL","--security-opt","no-new-privileges",
                        "--label","odisseu.environment.test="+ident,"--env","RELEASE_ANNOUNCER_ENABLED=false",
                        "--entrypoint","/bin/true",artifact],check=True,timeout=20,capture_output=True)
        existing=subprocess.run([*DOCKER,"inspect","--type=container",NAME],
                                capture_output=True,timeout=12,check=True)
    old,=json.loads(existing.stdout)
    a.need(old["Id"]!=expected_node,"test-rollback-fixture-object-aliased")
    role.verify_object(old,{"objectId":old["Id"],"imageDigest":artifact,
                           "definitionSha256":native.definition_digest(old)},ident)
    a.need(native.inspect_lab_node(expected_node)["State"]==current["State"],
           "test-rollback-fixture-original-node-state-drift")
    return {"objectId":old["Id"],"imageDigest":old["Image"],
            "definitionSha256":native.definition_digest(old),"environmentId":ident,"state":"stopped-no-pid"}
