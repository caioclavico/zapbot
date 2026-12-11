"""Installation-only authorization for the preparation Node, not link readiness.

The isolated rehearsal has no Docker, queue, signing or host entrypoint. Future
execution wiring must supply the real locked inventory, canonical artifact
inspection and append-once ledger before any import. No authorization created
here can serve as a health proof, readiness receipt, deploy or announcement.
"""
from copy import deepcopy
import hashlib
import re
import time

import a6_node_authorization_ec0c73e as v2
import a6_node_authorization_trust_ec0c73e as trust
import a6_node_operational_registry as registry
from a6_node_only_executor import _preflight
import a6_preparation_artifact_ec0c73e as profile
from a6_preparation_artifact_ec0c73e import IMAGE_ID as BUILD, OVERLAY
from a6_node_transition_registrar import BASE, checksum, need, validate_snapshot

PURPOSE = "odisseu-preparation-node-install-only-v1"
ACTION = "install-preparation-node-only"
MAX_AGE = 120
PRESERVED_JVM_DIGEST = "sha256:80c8c4155210badd4abe0d8cc81e547c0e2649d1812de8173eff7a74f3ef7c9b"


def authorization_fields(before, evidence, *, transaction, issued_at, expires_at):
    """Shared source fields; sign a hash of the full new artifact evidence."""
    profile.validate_evidence(evidence)
    legacy_fields=("scope","baseRevision","overlayRevision","imageId","archiveSha256","changes")
    fields=registry.authorization_fields(before=before,
        artifact={k:evidence[k] for k in legacy_fields},transaction=transaction,
        issued_at=issued_at,expires_at=expires_at)
    return {**fields,"buildHash":checksum(evidence)}


def _verify(*, authorization, signature, snapshot, held, holders, report, backup,
            exact_candidate_images, artifact, health_raw, health_bundle,
            attest_health, verify_operator, clock):
    need(type(authorization) is dict and authorization.get("purpose") == PURPOSE
         and authorization.get("action") == ACTION, "preparation-install-purpose-required")
    need(type(signature) is bytes and len(signature) == 64, "preparation-install-operator-required")
    need(held() is True and holders() is True, "preparation-install-origin-unguarded")
    before, evidence = deepcopy(snapshot()), deepcopy(artifact)
    images = {s: {"dockerId": d, "digest": d} for s, d in v2._digests().items()}
    gate = _preflight(before=before, report=report, backup=backup,
                      official_images=exact_candidate_images == images, evidence=evidence,
                      held=held, candidate_sha=v2.SHA, candidate_digests=v2._digests(),
                      verify_artifact=profile.validate_evidence)
    need(before["jvm"]["revision"] == BASE and before["jvm"]["image"] == PRESERVED_JVM_DIGEST,
         "preparation-install-jvm-mismatch")

    baseline = authorization_fields(before, evidence, transaction=authorization.get("transaction"),
        issued_at=authorization.get("issuedAt"), expires_at=authorization.get("expiresAt"))
    now = clock()
    need(type(now) is int and 1_600_000_000 <= now < 4_102_444_800
         and baseline["issuedAt"] <= now < baseline["expiresAt"]
         and baseline["expiresAt"] - baseline["issuedAt"] <= MAX_AGE,
         "preparation-install-expired")
    health = v2._decode(health_raw, line=True, code="preparation-install-health-format")
    health_at = v2._age(health, now, v2.HEALTH_MAX_AGE, code="preparation-install-health-stale")
    health_expires = health_at + v2.HEALTH_MAX_AGE
    need(baseline["expiresAt"] <= health_expires, "preparation-install-health-expires-first")
    need(health_raw == registry._bytes({
        **{k: gate[k] for k in ("sourceWindow", "sourcePlanHash")},
        "checkedAt": health_at, "operation": "isolated-health-check",
        "productionChanged": False, "purpose": "odisseu-isolated-candidate-health-v1",
        "sha": v2.SHA, "version": v2.VERSION, "sourceBuildRun": v2.BUILD,
        "sourceArtifactZips": v2._zips(),
        "verified": {s: {"digest": d, "health": "healthy"} for s, d in v2._digests().items()},
    }) + b"\n", "preparation-install-health-mismatch")
    ref = authorization.get("sigstoreProof")
    need(type(ref) is dict and type(ref.get("workflowCommit")) is str
         and re.fullmatch(r"[a-f0-9]{40}", ref["workflowCommit"]), "preparation-install-proof-ref")
    proof_ref = {"workflow": v2.WORKFLOW, "sourceRef": v2.REF,
                 "workflowCommit": ref["workflowCommit"],
                 "subjectSha256": hashlib.sha256(health_raw).hexdigest()}
    expected = {**baseline, "purpose": PURPOSE, "action": ACTION, "candidateVersion": v2.VERSION,
                "candidateSha": v2.SHA, "candidateImages": images, "manifestSha256": v2.MANIFEST,
                "sigstoreProof": proof_ref}
    raw = registry._bytes(expected)
    need(registry._bytes(authorization) == raw, "preparation-install-fields-mismatch")
    need(attest_health(health_raw, health_bundle, **proof_ref, now=now) is True,
         "preparation-install-sigstore-unverified")
    need(verify_operator(raw, signature) is True, "preparation-install-operator-invalid")
    need(held() is True and holders() is True and snapshot() == before,
         "preparation-install-origin-drift")
    ended = clock()
    need(type(ended) is int and now <= ended < baseline["expiresAt"],
         "preparation-install-expired")
    return before, gate, expected


def verify_with_enrolled_trust(*, authorization, signature, snapshot, held, holders, report,
                               backup, exact_candidate_images, artifact, health_raw, health_bundle):
    """Verify-only: no ledger consumption, image import, or operational grant."""
    _verify(authorization=authorization, signature=signature, snapshot=snapshot, held=held,
            holders=holders, report=report, backup=backup, exact_candidate_images=exact_candidate_images,
            artifact=artifact, health_raw=health_raw, health_bundle=health_bundle,
            attest_health=trust._sigstore, verify_operator=trust._operator_signature,
            clock=lambda: int(time.time()))
    return True


def _consume_attempt(ledger, auth, gate):
    """Durably reserve this exact signed transaction using the existing append-once writer."""
    return registry._put_new(ledger, {"purpose": "odisseu-preparation-install-attempt-v1",
        "authorization": auth, "preflightHash": checksum(gate), "linkAuthorized": False,
        "deployAuthorized": False, "announcementAuthorized": False})


def _check_model(before, after):
    validate_snapshot(after)
    need(all(after[k] == before[k] for k in registry.PROTECTED), "preparation-install-protected-drift")
    node = after["node"]
    need(node["id"] != before["node"]["id"] and node["revision"] == OVERLAY
         and node["image"] == BUILD, "preparation-install-observed-node-mismatch")
    need(registry._mounts(node["mounts"]) ==
         {**registry._mounts(before["node"]["mounts"]), **registry._mounts(list(registry.SCOPE_MOUNTS))},
         "preparation-install-observed-mounts-mismatch")


def rehearse(*, ledger, model, **inputs):
    """Model one Node replacement in memory; use a disposable real filesystem ledger.

    'model' never observes or controls Docker. An attempted transaction is
    burned even if the simulated installation later fails. Returned status
    deliberately has none of the schema or authority of a readiness receipt.
    """
    before, gate, auth = _verify(**inputs)
    def stable():
        need(inputs["held"]() is True and inputs["holders"]() is True
             and inputs["snapshot"]() == before, "preparation-install-origin-drift")
        now = inputs["clock"]()
        need(type(now) is int and auth["issuedAt"] <= now < auth["expiresAt"],
             "preparation-install-expired")
    stable()
    _consume_attempt(ledger, auth, gate)
    stable()
    after = model(deepcopy(before), BUILD, deepcopy(registry.SCOPE_MOUNTS))
    _check_model(before, after)
    stable()
    return {"purpose": "odisseu-preparation-install-rehearsal-v1", "productionChanged": False,
            "nodeImageSha": after["node"]["revision"], "jvmImageSha": after["jvm"]["revision"],
            "linkAuthorized": False, "deployAuthorized": False, "announcementAuthorized": False}
