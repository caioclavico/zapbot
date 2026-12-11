"""Second Node-only preparation transition: shared verification and inert rehearsal.

No host entry point, Docker, key access, transport, CLI or publishing permission.
The first-install executor and its provider remain unchanged.
"""
from copy import deepcopy
import hashlib
from pathlib import Path
import re

import a6_link_announcement_scope_ec0c73e as scope
import a6_node_authorization_ec0c73e as v2
import a6_node_authorization_trust_ec0c73e as trust
import a6_node_operational_registry as reg
import a6_preparation_post_readiness as post
from a6_link_canonical_host import CanonicalEc0c73eHostAdapter
from a6_link_executor_readiness import candidate_readiness_ec0c73e
from a6_node_transition_artifact import _verify as verify_archive
from a6_node_transition_registrar import BASE, checksum, need, validate_snapshot

BUILD_RUN = 48703866420
ARTIFACT_ID = 16482583122
SIZE = 397374403
OVERLAY = "66463cfc49c9325526554bf04024244ceb0bccbf"
IMAGE = "sha256:18f55620e2755f767caa51d6fc745b243501795ed10cca98b3c590d570b86d8e"
ZIP = "890ca3debfeddeea6163a0173b34226a3c442e53fe266edea5339a67a0d5280d"
TAR = "0c44f874506215a9b794a21f6ea183f40caa46b5c86aaa29db8e50d203bcb902"
CONFIG = "sha256:44a86f592e605dcbb8fe798488d0eec4cf39de4dd77ab844636107b7b79c4201"
PURPOSE = "odisseu-preparation-corrected-node-only-v1"
ACTION = "replace-registered-preparation-node-only"
RESERVATION = "odisseu-preparation-corrected-attempt-v1"
RECORD = "odisseu-preparation-corrected-observation-v1"
NO_ACTION = post.NO_ACTION
ORIGIN_PURPOSE = "odisseu-node-only-source-v2"
HEX48 = re.compile("[a-f0-9]{48}")
HEX64 = re.compile("[a-f0-9]{64}")
MAX_AGE = 120


def pins():
    return {"scope": "node-preparation-only", "baseRevision": BASE, "overlayRevision": OVERLAY,
            "imageId": IMAGE, "archiveSha256": ZIP, "archiveTarSha256": TAR, "configDigest": CONFIG,
            "changes": {
                "src/zapbot/core.cljs": "358339db8dc0098c563c96784d13fc41472bdfa5c9288a15e2dd61eb04af15d4",
                "scripts/lib/a6-link-announcement-scope.cjs":
                    "6c6483ae3104b4654cc9192b3ec4d5e6e392547dff650aaf58d40f198280c900",
            }}


def verify_pinned_archive(path):
    path = Path(path)
    need(path.is_file() and not path.is_symlink() and path.stat().st_size == SIZE,
         "corrected-node-zip-size-mismatch")
    p = pins()
    return verify_archive(path, expected_changes=p["changes"], zip_sha=ZIP, overlay=OVERLAY,
                          pin={k:p[k] for k in ("imageId","archiveTarSha256","configDigest")})


def _images():
    return {k:{"dockerId":v,"digest":v} for k,v in v2._digests().items()}


def _fields(before, old_attempt, old_record, transaction, issued, expires, proof):
    need(type(transaction) is str and HEX48.fullmatch(transaction)
         and transaction != old_attempt["authorization"]["transaction"], "corrected-node-transaction-invalid")
    need(type(issued) is type(expires) is int and old_record["observedAt"] <= issued < expires
         and expires-issued<=MAX_AGE, "corrected-node-time-invalid")
    need(type(proof) is dict and set(proof)=={"workflow","sourceRef","workflowCommit","subjectSha256"}
         and proof["workflow"]==v2.WORKFLOW and proof["sourceRef"]==v2.REF
         and proof["workflowCommit"]==trust.HEALTH_WORKFLOW_COMMIT
         and isinstance(proof["subjectSha256"],str) and HEX64.fullmatch(proof["subjectSha256"]),
         "corrected-node-proof-ref-invalid")
    return {"purpose":PURPOSE,"action":ACTION,"transaction":transaction,"issuedAt":issued,"expiresAt":expires,
            "sourceWindow":before["sourceWindow"],"sourcePlanHash":before["sourcePlanHash"],
            "checkpointHash":before["checkpointHash"],"hold":True,"originHash":checksum(before),
            "oldAttemptHash":checksum(old_attempt),"oldRecordHash":checksum(old_record),
            "fromNode":before["node"]["image"],"toNode":IMAGE,"buildHash":checksum(pins()),
            "scopeMountHash":checksum(reg._mounts(before["node"]["mounts"])),
            "jvmImageSha":before["jvm"]["revision"],"jvmDigest":before["jvm"]["image"],
            "candidateSha":v2.SHA,"candidateVersion":v2.VERSION,"candidateImages":_images(),
            "manifestSha256":v2.MANIFEST,"sigstoreProof":proof}


def _cached(image):
    need(type(image) is dict and image.get("Id")==IMAGE and image.get("Architecture")=="amd64"
         and image.get("Os")=="linux", "corrected-node-cache-invalid")
    c=image.get("Config") or {}; labels=c.get("Labels") or {}
    need(c.get("User")=="1000:1000" and labels.get("org.opencontainers.image.revision")==OVERLAY
         and labels.get("io.odisseu.node.base-revision")==BASE
         and labels.get("io.odisseu.artifact.scope")=="node-preparation-only", "corrected-node-cache-invalid")


def _after(before, observed, retained):
    validate_snapshot(observed)
    need(all(observed[k]==before[k] for k in reg.PROTECTED), "corrected-node-protected-drift")
    node=observed["node"]; prior=before["node"]
    need(node=={**prior,"id":node["id"],"image":IMAGE,"revision":OVERLAY}
         and node["id"]!=prior["id"] and retained=={**prior,"running":False,"state":"exited"},
         "corrected-node-observation-invalid")


def rehearse(*, lab_root, authorization, signature, snapshot, old_lineage, held, holders, clock,
             read_artifact, inspect_image, health_raw, health_bundle, attest, verify_operator, simulate):
    """Append through the real controller, injecting only an inert replacement."""
    return _execute(attempts=Path(lab_root)/"new-attempts", records=Path(lab_root)/"new-records",
        authorization=authorization, signature=signature, snapshot=snapshot, old_lineage=old_lineage,
        held=held, holders=holders, clock=clock, read_artifact=read_artifact, inspect_image=inspect_image,
        health_raw=health_raw, health_bundle=health_bundle, attest=attest, verify_operator=verify_operator,
        replace=lambda before, image, guard: simulate(before,image))


def _execute(*, attempts, records, authorization, signature, snapshot, old_lineage, held, holders,
             clock, read_artifact, inspect_image, health_raw, health_bundle, attest, verify_operator, replace):
    need(type(authorization) is dict and authorization.get("purpose")==PURPOSE
         and authorization.get("action")==ACTION and type(signature) is bytes and len(signature)==64,
         "corrected-node-authorization-required")
    need(held() is True and holders() is True, "corrected-node-origin-unguarded")
    before=deepcopy(snapshot())
    first_attempt,first_record,original_hotfix=deepcopy(old_lineage())
    post.reconcile(attempt=first_attempt,record=first_record,observed=before,retained=original_hotfix,
                   clock=clock,verify_operator=verify_operator)
    need(read_artifact()==pins(), "corrected-node-artifact-mismatch")
    now=clock()
    dig,health_at=scope._health_binding(health_raw,health_bundle,at=now,window=before["sourceWindow"],
                                      origin=before["sourcePlanHash"],attest=attest)
    proof={"workflow":v2.WORKFLOW,"sourceRef":v2.REF,"workflowCommit":trust.HEALTH_WORKFLOW_COMMIT,
           "subjectSha256":dig}
    expected=_fields(before,first_attempt,first_record,authorization.get("transaction"),
                     authorization.get("issuedAt"),authorization.get("expiresAt"),proof)
    need(reg._bytes(authorization)==reg._bytes(expected) and expected["expiresAt"]<=health_at+v2.HEALTH_MAX_AGE,
         "corrected-node-authorization-mismatch")
    need(verify_operator(reg._bytes(expected),signature) is True, "corrected-node-signature-invalid")

    def current():
        reserved=clock()
        need(type(reserved) is int and expected["issuedAt"]<=reserved<expected["expiresAt"],
             "corrected-node-expired")
        need(held() is True and holders() is True and snapshot()==before
             and old_lineage()==(first_attempt,first_record,original_hotfix), "corrected-node-origin-drift")
        return reserved

    _cached(inspect_image(IMAGE))
    need(attempts.is_dir() and records.is_dir() and attempts.resolve()!=records.resolve(),
         "corrected-node-fixture-storage-missing")
    reserved={"purpose":RESERVATION,"authorization":expected,"priorNode":before["node"],
              "reservedAt":current(),**NO_ACTION}
    target=reg._put_new(attempts,reserved)
    def guard():
        current()
        need((attempts/target).read_bytes()==reg._bytes(reserved)+b"\n", "corrected-node-reservation-drift")
    _cached(inspect_image(IMAGE))
    guard()
    observed,retained=replace(deepcopy(before),IMAGE,guard)
    _after(before,observed,retained)
    need(held() is True and holders() is True and old_lineage()==(first_attempt,first_record,original_hotfix),
         "corrected-node-origin-drift")
    result={"purpose":RECORD,"authorization":expected,"attemptHash":checksum(reserved),
            "observedNodeHash":checksum(observed["node"]),"observedAt":clock(),
            "signature":signature.hex(),**NO_ACTION}
    reg._put_new(records,result)
    return reserved,result,observed,retained


def reconcile(*, attempt, record, observed, retained, old_lineage, clock, verify_operator):
    """Recognize a corrected Node only with both immutable authorization records."""
    need(type(attempt) is dict and set(attempt)=={"purpose","authorization","reservedAt","priorNode",*NO_ACTION}
         and attempt["purpose"]==RESERVATION, "corrected-node-reservation-invalid")
    need(type(record) is dict and set(record)=={"purpose","authorization","attemptHash","observedNodeHash",
         "observedAt","signature",*NO_ACTION} and record["purpose"]==RECORD
         and record["attemptHash"]==checksum(attempt) and record["observedNodeHash"]==checksum(observed["node"]),
         "corrected-node-record-invalid")
    need(all(x[k] is False for x in (attempt,record) for k in NO_ACTION),
         "corrected-node-unexpected-grant")
    signed=attempt["authorization"]
    need(type(signed) is dict and signed==record["authorization"], "corrected-node-record-unbound")
    before={**observed,"node":attempt["priorNode"]}
    old_a,old_r,original_hotfix=old_lineage
    baseline=post.reconcile(attempt=old_a,record=old_r,observed=before,retained=original_hotfix,
                            clock=clock,verify_operator=verify_operator)
    expected=_fields(before,old_a,old_r,signed.get("transaction"),signed.get("issuedAt"),signed.get("expiresAt"),
                     signed.get("sigstoreProof"))
    now=clock();reserved=attempt["reservedAt"];at=record["observedAt"]
    need(type(now) is type(reserved) is type(at) is int and expected["issuedAt"]<=reserved<expected["expiresAt"]
         and reserved<=at<=now, "corrected-node-reservation-time-invalid")
    sig=record["signature"]
    need(signed==expected and isinstance(sig,str) and re.fullmatch("[a-f0-9]{128}",sig)
         and verify_operator(reg._bytes(expected),bytes.fromhex(sig)) is True,
         "corrected-node-signature-invalid")
    _after(before,observed,retained)
    return baseline


def unsigned_body(*, read_plan, read_images, read_backup, read_scope, read_chain, clock, verify_operator):
    """Lab seam: canonical host probes twice, no signing or network publishing."""
    observations=[]
    def baseline(*,expected_plan):
        data=deepcopy(read_chain())
        state=data["observed"]
        plan,pin=read_plan()
        need(plan==expected_plan and pin==state["sourcePlanHash"] and plan.get("window")==state["sourceWindow"],
             "corrected-node-plan-drift")
        out=reconcile(**data,clock=clock,verify_operator=verify_operator)
        need(read_chain()==data, "corrected-node-lineage-drift")
        origin=post._origin_summary(data["record"],state)
        origin.update(purpose=ORIGIN_PURPOSE,predecessorRecordSha256=checksum(data["old_lineage"][1]))
        observations.append(origin)
        return out
    host=CanonicalEc0c73eHostAdapter(read_plan=read_plan,official_preflight=baseline,read_images=read_images,
                                     read_backup=read_backup,read_active_groups=read_scope)
    body=candidate_readiness_ec0c73e(host=host,read_plan=read_plan,read_images=read_images,clock=clock)
    need(len(observations)==2 and observations[0]==observations[1], "corrected-node-lineage-drift")
    return {**body,"origin":observations[0]}

