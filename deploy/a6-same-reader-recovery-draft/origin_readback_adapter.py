"""Protected data adapter between the real test receipt and genesis input.

There is no registration CLI here. Only the dedicated test supervisor can own
the systemd transaction; the current production update supervisor is not it.
"""
import json
import os
import re
import stat
import subprocess
from pathlib import Path

import environment_acceptance as accept

HEX=re.compile(r"[0-9a-f]{64}\Z")
TX=re.compile(r"[0-9a-f]{48}\Z")
NODE_NAME="/odisseu-a6-test-origin-node"
TEST_NETWORK="odisseu-a6-test-origin-network"
DOCKER_SOCKET=Path("/run/docker.sock")
SESSION_MOUNT="/app/.wwebjs_auth_staging"
MAINTENANCE_FILE=SESSION_MOUNT+"/private/maintenance.json"


def require_durable_maintenance(row):
    env=row["Config"]["Env"]
    files=[e.split("=",1)[1] for e in env if e.startswith("ODISSEU_NODE_MAINTENANCE_FILE=")]
    tokens=[e.split("=",1)[1] for e in env if e.startswith("ODISSEU_NODE_MAINTENANCE_TOKEN=")]
    mounts=[m for m in row["Mounts"] if m["Destination"]==SESSION_MOUNT]
    accept.need(files==[MAINTENANCE_FILE] and len(tokens)==1 and HEX.fullmatch(tokens[0]) and
                len(mounts)==1 and mounts[0]["Type"]=="bind" and mounts[0]["RW"] is True and
                mounts[0]["Source"]==str(accept.ROOT/"node-session"),
                "test-node-durable-maintenance-not-configured")
    return True


def accepted_input():
    enrolled,plan,host,enrollment_hash=accept.enrollment()
    proof=accept.restore_verified(enrolled,host,enrollment_hash)
    recorded=accept.private(accept.ROOT/"accepted.json")
    accept.need(recorded==accept.enc(proof|{"acceptance":"TEST_ORIGIN_ACCEPTED_V1"}),
                "genesis-test-backup-not-accepted")
    accept.need(accept.observe()==host,"genesis-test-host-drift")
    return enrolled,plan,host,enrollment_hash,recorded,proof


def inspect_lab_node(object_id):
    accept.need(isinstance(object_id,str) and HEX.fullmatch(object_id),
                "genesis-test-node-identity-invalid")
    st=DOCKER_SOCKET.lstat()
    accept.need(stat.S_ISSOCK(st.st_mode) and st.st_uid==0,"genesis-docker-socket-untrusted")
    rows=json.loads(subprocess.run(
       ["/usr/bin/docker","--host","unix:///run/docker.sock","inspect","--type=container",object_id],
       capture_output=True,timeout=12,check=True).stdout)
    accept.need(isinstance(rows,list) and len(rows)==1,"genesis-test-node-ambiguous")
    return rows[0]


def definition(row):
    """One test digest contract for creation, admission, restart and proof."""
    node = {k:row[k] for k in ("Id","Name","Image","Path","Args","Config","HostConfig")}
    mounts = row["Mounts"]
    accept.need(len({m["Destination"] for m in mounts}) == len(mounts),
                "genesis-test-node-ambiguous-mounts")
    networks = row["NetworkSettings"]["Networks"]
    accept.need(isinstance(networks,dict),"genesis-test-node-network-definition-invalid")
    # IP, endpoint and State can change on a legitimate restart.
    node["Mounts"] = sorted(mounts,key=lambda m:m["Destination"])
    node["Networks"] = {n:{k:v.get(k) for k in ("NetworkID","Aliases","IPAMConfig","Links","DriverOpts")}
                        for n,v in networks.items()}
    return node


def definition_digest(row):
    return accept.sha(accept.enc(definition(row)))


def readback_input(environment_id, *, include_docker_row=False):
    e,plan,host,enroll_hash,accepted,proof=accepted_input()
    ident=accept.sha(accept.enc(host))
    accept.need(ident==environment_id,"genesis-test-environment-divergent")
    raw=accept.private(accept.ROOT/"node-role.json")
    node=accept.obj(raw)
    trust=accept.obj(accept.private(accept.AUTH/"trust.json"))
    pub=accept.private(accept.AUTH/"issuer.pub",4096)
    accept.need(accept.sha(pub)==trust["issuerPublicSha256"],"genesis-role-issuer-divergent")
    accept.verify_signature(raw,accept.private(accept.ROOT/"node-role.sig",128),pub)
    accept.need(set(node)=={"kind","environmentId","enrollmentSha256","acceptedSha256","objectId",
                            "imageDigest","definitionSha256","transaction"} and
                node["kind"]=="TEST_GENESIS_NODE_ROLE_V1" and node["environmentId"]==ident and
                node["enrollmentSha256"]==enroll_hash and node["acceptedSha256"]==accept.sha(accepted) and
                isinstance(node["transaction"],str) and TX.fullmatch(node["transaction"]),
                "genesis-test-node-role-divergent")
    row=inspect_lab_node(node["objectId"])
    checked=definition(row)
    env={}
    for entry in checked["Config"].get("Env",[]):
        key,sep,val=entry.partition("=")
        accept.need(bool(sep) and key not in env,"genesis-test-node-invalid-environment")
        env[key]=val
    accept.need(checked["Name"]==NODE_NAME and row["Id"]==node["objectId"] and
                checked["Image"]=="sha256:"+node["imageDigest"] and
                checked["Config"].get("Labels",{}).get("odisseu.environment.test")==ident and
                checked["HostConfig"]["NetworkMode"] in {"none",TEST_NETWORK} and
                checked["HostConfig"].get("Privileged") is not True and
                not checked["HostConfig"].get("PortBindings") and
                env.get("RELEASE_ANNOUNCER_ENABLED")=="false" and
                env.get("RELEASE_ANNOUNCEMENT_GROUP_BATCH","false")=="false" and
                row["State"]["Status"]=="created" and row["State"]["Pid"]==0 and
                definition_digest(row)==node["definitionSha256"],
                "genesis-test-node-live-definition-divergent")
    accept.need(accept.observe()==host,"genesis-test-host-drift")
    origin={"environment":"test","environmentId":ident}
    retained_plan=origin|{"accepted":True,"signedPlanSha256":e["planSha256"]}
    backup=origin|{"accepted":True,"restoreIsolated":True,"manifestVerified":True,
                   "manifestSha256":proof["manifestSha256"],"receiptSha256":accept.sha(accepted),
                   "planSha256":accept.sha(accept.enc(retained_plan))}
    observed=origin|{"objectId":node["objectId"],"imageDigest":node["imageDigest"],
                     "announcerDisabled":True}
    attempt=origin|{"transaction":node["transaction"],"requestSha256":accept.sha(raw),
                    "planSha256":backup["planSha256"], "backupSha256":accept.sha(accept.enc(backup)),
                    "objectId":node["objectId"],"imageDigest":node["imageDigest"],
                    "definitionSha256":node["definitionSha256"]}
    evidence=(retained_plan,backup,observed,attempt)
    return (evidence,row) if include_docker_row else evidence



class AcceptedTestInputs:
    """Data-provider mixin; does not give any authority to install or activate."""
    def enroll_and_read_accepted_test_origin(self, environment_id):
        return readback_input(environment_id)
