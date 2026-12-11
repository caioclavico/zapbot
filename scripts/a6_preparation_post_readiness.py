"""Receipt-body preparation after a recorded Node-only install; never mutates."""
from copy import deepcopy
import json
import os
from pathlib import Path
import re
import stat
import time

import a6_node_authorization_ec0c73e as v2
import a6_node_authorization_trust_ec0c73e as trust
import a6_node_operational_registry as registry
import a6_preparation_artifact_ec0c73e as profile
import a6_preparation_install_authorization as auth
from a6_link_canonical_host import CanonicalEc0c73eHostAdapter, canonical_backup_readback
from a6_link_executor_readiness import candidate_readiness_ec0c73e
from a6_node_only_executor import ATTEMPTS, _docker_read, _same_datomic_holders
from a6_node_transition_registrar import checksum, need
from a6_preparation_install_executor import RECORDS

PLAN = Path("/etc/odisseu-web-deploy/release/plan.json")
ORIGIN_PURPOSE = "odisseu-node-only-source-v1"
NO_ACTION = {"linkAuthorized": False, "deployAuthorized": False, "announcementAuthorized": False}


def reconcile(*, attempt, record, observed, retained, clock, verify_operator):
    """Verify both linked records, enrolled signature and live/retained inventory."""
    attempt, record, observed, retained = map(deepcopy, (attempt,record,observed,retained))
    need(type(attempt) is dict and set(attempt)=={"purpose","authorization","preflightHash",
         "reservedAt","priorNode",*NO_ACTION} and attempt["purpose"]=="odisseu-preparation-install-attempt-v2",
         "post-install-attempt-missing-or-invalid")
    need(type(record) is dict and set(record)=={"purpose","authorization","signature","preflightHash",
         "attemptHash","observedNodeHash","observedAt",*NO_ACTION}
         and record["purpose"]=="odisseu-preparation-install-observation-v1",
         "post-install-record-missing-or-invalid")
    need(all(doc[k] is False for doc in (attempt,record) for k in NO_ACTION),
         "post-install-unexpected-grant")
    signed = attempt["authorization"]
    need(type(signed) is dict and signed==record["authorization"]
         and record["attemptHash"]==checksum(attempt), "post-install-record-unbound")
    before = {**observed,"node":attempt["priorNode"]}
    evidence = profile.pinned_evidence()
    expected = auth.authorization_fields(before,evidence,transaction=signed.get("transaction"),
        issued_at=signed.get("issuedAt"),expires_at=signed.get("expiresAt"))
    proof = signed.get("sigstoreProof")
    need(type(proof) is dict and set(proof)=={"workflow","sourceRef","workflowCommit","subjectSha256"}
         and proof["workflow"]==v2.WORKFLOW and proof["sourceRef"]==v2.REF
         and proof["workflowCommit"]==trust.HEALTH_WORKFLOW_COMMIT
         and isinstance(proof["subjectSha256"],str) and re.fullmatch(r"[a-f0-9]{64}",proof["subjectSha256"]),
         "post-install-proof-ref-invalid")
    expected.update(purpose=auth.PURPOSE,action=auth.ACTION,candidateVersion=v2.VERSION,
        candidateSha=v2.SHA,candidateImages={s:{"dockerId":d,"digest":d} for s,d in v2._digests().items()},
        manifestSha256=v2.MANIFEST,sigstoreProof=proof)
    need(registry._bytes(signed)==registry._bytes(expected), "post-install-authorized-origin-mismatch")
    now=clock()
    need(all(type(t) is int for t in (attempt["reservedAt"],record["observedAt"],now))
         and expected["expiresAt"]-expected["issuedAt"]<=auth.MAX_AGE
         and expected["issuedAt"]<=attempt["reservedAt"]<expected["expiresAt"]
         and attempt["reservedAt"]<=record["observedAt"]<=now, "post-install-reservation-time-invalid")
    gate={"sourceWindow":before["sourceWindow"],"sourcePlanHash":before["sourcePlanHash"],
          "checkpointHash":before["checkpointHash"],"originHash":checksum(before),
          "candidateSha":v2.SHA,"candidateDigests":v2._digests(),"buildHash":checksum(evidence)}
    need(attempt["preflightHash"]==record["preflightHash"]==checksum(gate),
         "post-install-preflight-drift")
    sig=record["signature"]
    need(isinstance(sig,str) and re.fullmatch(r"[a-f0-9]{128}",sig)
         and verify_operator(registry._bytes(expected),bytes.fromhex(sig)) is True,
         "post-install-operator-signature-invalid")
    auth._check_model(before,observed)
    need(record["observedNodeHash"]==checksum(observed["node"]), "post-install-live-node-drift")
    prior=before["node"]
    need(type(retained) is dict and retained=={**prior,"running":False,"state":"exited"},
         "post-install-retained-node-drift")
    return {"state":"baseline-verified","scope":"preparation-only","deployStarted":False,"blocked":[],
            "rollback_preserved":{s:{"container":observed[k]["id"],"image":observed[k]["image"]}
                                   for s,k in (("node","rollbackNode"),("jvm","rollbackJvm"))}}


def _origin_summary(record, observed):
    """Wire summary only; call exclusively after reconcile and live rechecks."""
    return {
        "purpose": ORIGIN_PURPOSE, "sourceWindow": observed["sourceWindow"],
        "sourcePlanHash": observed["sourcePlanHash"], "checkpointHash": observed["checkpointHash"],
        "recordSha256": checksum(record), "hold": True,
        "nodeRevision": observed["node"]["revision"], "nodeDigest": observed["node"]["image"],
        "jvmRevision": observed["jvm"]["revision"], "jvmDigest": observed["jvm"]["image"],
    }


def _read_record(root,transaction):
    need(type(transaction) is str and re.fullmatch(r"[a-f0-9]{48}",transaction),
         "post-install-transaction-invalid")
    registry._trusted(root,0o700,stat.S_ISDIR)
    p=registry._trusted(root/(transaction+".json"),0o600,stat.S_ISREG)
    with p.open("rb") as f: raw=f.read(32769)
    need(0<len(raw)<=32768, "post-install-record-size-invalid")
    doc=json.loads(raw)
    need(registry._bytes(doc)+b"\n"==raw, "post-install-record-format-invalid")
    return doc


def _retained(transaction):
    result=_docker_read(["docker","inspect","odisseu-node-retained-"+transaction])
    need(result.returncode==0, "post-install-retained-unreadable")
    doc,=json.loads(result.stdout)
    need(doc["Name"]=="/odisseu-node-retained-"+transaction, "post-install-retained-wrong-name")
    image=_docker_read(["docker","image","inspect",doc["Image"]])
    need(image.returncode==0,"post-install-retained-image-unreadable")
    img,=json.loads(image.stdout)
    need(img["Id"]==doc["Image"],"post-install-retained-image-drift")
    return {"id":doc["Id"],"image":doc["Image"],
        "revision":img["Config"]["Labels"]["org.opencontainers.image.revision"],
        "running":doc["State"]["Running"],"state":doc["State"]["Status"],
        "autoRemove":doc["HostConfig"]["AutoRemove"],"mounts":registry.canonical_docker_mounts(doc["Mounts"])}


def host_after_install(*, transaction, read_plan, read_images, health_raw, health_bundle, include_origin=False):
    """Root-managed read-only adapter. Returns an unsigned body, not an authorization.

    read_plan and read_images must be the trusted source plan and official image
    inspection; no HTTP input, cached group list, flag write or transport here.
    """
    observations = []

    def baseline(*, expected_plan):
        current=registry.read_live_snapshot()
        plan,pin=read_plan()
        need(plan==expected_plan and pin==current["sourcePlanHash"]
             and plan.get("window")==current["sourceWindow"] and _same_datomic_holders(),
             "post-install-source-drift")
        a=_read_record(ATTEMPTS,transaction)
        r=_read_record(RECORDS,transaction)
        old=_retained(transaction)
        result=reconcile(attempt=a,record=r,observed=current,retained=old,
                         clock=lambda:int(time.time()),verify_operator=trust._operator_signature)
        need(registry.read_live_snapshot()==current and _same_datomic_holders()
             and _read_record(ATTEMPTS,transaction)==a and _read_record(RECORDS,transaction)==r
             and _retained(transaction)==old, "post-install-source-drift")
        if include_origin:
            observations.append(_origin_summary(r, current))
        return result
    from a6_node_operational_registry import SCOPE_MOUNTS
    host=CanonicalEc0c73eHostAdapter.with_local_announcement_scope(
        read_plan=read_plan,official_preflight=baseline,read_images=read_images,
        read_backup=canonical_backup_readback,socket_path=SCOPE_MOUNTS[0]["Source"]+"/announcement-scope.sock",
        key_path=SCOPE_MOUNTS[1]["Source"],health_raw=health_raw,health_bundle=health_bundle)
    ready = candidate_readiness_ec0c73e(host=host,read_plan=read_plan,read_images=read_images,
                                      clock=lambda:int(time.time()))
    if include_origin:
        need(len(observations)==2 and observations[0]==observations[1], "post-install-origin-observations-drift")
        return {**ready, "origin": observations[0]}
    return ready


def observe_candidate_images(sha, inspect):
    """Read both official tags and immutable IDs; no retrieval or import."""
    from a6_production_deploy import image_tag
    need(sha==v2.SHA, "post-install-candidate-images-unverified")
    pins=v2._digests()
    refs=[ref for role,digest in pins.items()
          for ref in (image_tag(role,sha),digest)]
    result=inspect(["docker","image","inspect",*refs])
    need(result.returncode==0,"post-install-candidate-images-unverified")
    docs=json.loads(result.stdout)
    need(type(docs) is list and len(docs)==len(refs),"post-install-candidate-images-unverified")
    observed={}
    for index,(role,digest) in enumerate(pins.items()):
        pair=docs[2*index:2*index+2]
        need(all(type(d) is dict and d.get("Architecture")=="amd64"
             and d.get("Id")==digest
             and (d.get("Config",{}).get("Labels") or {}).get("org.opencontainers.image.revision")==sha
             and refs[2*index] in (d.get("RepoTags") or [])
             for d in pair),
             "post-install-candidate-images-unverified")
        observed[role]={"dockerId":pair[1]["Id"],"digest":digest}
    return observed


def host_after_install_enrolled(*, transaction, health_raw, health_bundle, include_origin=False):
    """Concrete enrolled host reader; no signer, publishing route or queue."""
    need(os.geteuid()==0, "post-install-root-required")

    def read_plan():
        fd=os.open(PLAN,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        with os.fdopen(fd,"rb") as f:
            info=os.fstat(f.fileno())
            need(stat.S_ISREG(info.st_mode) and info.st_nlink==1 and not info.st_mode&0o022
                 and 0<info.st_size<=1048576, "post-install-plan-untrusted")
            raw=f.read(info.st_size+1)
            need(len(raw)==info.st_size, "post-install-plan-drift")
        from hashlib import sha256
        return json.loads(raw),sha256(raw).hexdigest()

    def read_images(sha):
        return observe_candidate_images(sha,_docker_read)

    return host_after_install(transaction=transaction,read_plan=read_plan,read_images=read_images,
                              health_raw=health_raw,health_bundle=health_bundle,include_origin=include_origin)
