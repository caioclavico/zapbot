"""Read-only authorization contract for ec0c73e. Not wired to a host entrypoint.

Evidence callbacks are trust boundaries, not values parsed from a request.
There are deliberately no defaults, signing, queue, Docker or write paths.
"""
from copy import deepcopy
import hashlib
import json
import re

import a6_node_operational_registry as registry
from a6_node_only_executor import _preflight
from a6_node_transition_registrar import need

PURPOSE = "odisseu-node-only-registration-authorization-v2"
SHA = "ec0c73ed3d3ca0045322d37bc89b7b05160ea2da"
VERSION = "0.23.0"
MANIFEST = "8d2e2275a48019369abe336e4ed84585512bba437f286b9ce9f8b33ce24d75b9"
BUILD = 48655117311
WORKFLOW = "caioclavico/zapbot/.github/workflows/a6-link-health-ec0c73e.yml"
REF = "refs/pull/217/merge"
HEALTH_MAX_AGE = 600
READY_MAX_AGE = 35
DEPS = ("imagePreparer", "backupRegistrar", "announcementScope")


def _digests():
    return {
        "node": "sha256:56001eb33e3f71bfc97981b45b9464d018daed836a70e537386e92e691960793",
        "jvm": "sha256:10689586c4e35f772f57d794709c70443992a76c8b14dc83601b09007767dffd",
    }


def _zips():
    return {
        "node": "sha256:3bdc6e87bb0e61a05ff57570d339084d20310bef8e0d05e462201b7abeb48436",
        "jvm": "sha256:cd5cc6e2ac7dac3e803ebe0c75c34754636226ac694d0bff58ecca2fdf6e06dd",
    }


def _decode(raw, *, line, code):
    need(type(raw) is bytes and 0 < len(raw) <= 4096, code)
    doc = json.loads(raw)
    need(type(doc) is dict and raw == registry._bytes(doc) + (b"\n" if line else b""), code)
    return doc


def _hash(raw):
    return hashlib.sha256(raw).hexdigest()


def _age(doc, now, ttl, *, code):
    checked = doc.get("checkedAt")
    need(type(checked) is int and 0 <= now - checked < ttl, code)
    return checked


def verify_authorization(*, authorization, signature, read_origin, held, holders, report,
                         backup, exact_images, artifact, health_raw, health_bundle,
                         readiness_raw, readiness_envelope, attest_health,
                         authenticate_readiness, verify_operator_signature, clock):
    """Check the v2 format; return no grant, payload, receipt or execution state.

    attest_health must cryptographically bind the exact bytes and subject to the
    trusted workflow commit, hosted runner, ref and verified Sigstore timestamp
    (see a6_link_health_ec0c73e.verified). authenticate_readiness must independently
    authenticate the exact bytes against the enrolled production executor key,
    never the observer, a fixture, or a sender-provided trust configuration.
    Both adapters are required; neither is installed or enabled by this module.
    """
    need(type(authorization) is dict and authorization.get("purpose") == PURPOSE,
         "node-authorization-v2-required")
    expected_images = {s: {"dockerId": d, "digest": d} for s, d in _digests().items()}
    need(authorization.get("candidateSha") == SHA
         and authorization.get("candidateVersion") == VERSION
         and authorization.get("candidateImages") == expected_images
         and authorization.get("manifestSha256") == MANIFEST,
         "node-authorization-v2-candidate-mismatch")
    need(type(signature) is bytes and len(signature) == 64, "node-authorization-v2-operator-required")
    need(held() is True and holders() is True, "node-authorization-v2-origin-unguarded")
    before, evidence = deepcopy(read_origin()), deepcopy(artifact)
    gate = _preflight(before=before, report=report, backup=backup,
                      official_images=exact_images == expected_images,
                      evidence=evidence, held=held, candidate_sha=SHA, candidate_digests=_digests())
    origin = {k: gate[k] for k in ("sourceWindow", "sourcePlanHash")}
    now = clock()
    need(type(now) is int and 1_600_000_000 <= now < 4_102_444_800,
         "node-authorization-v2-clock-invalid")
    baseline = registry.authorization_fields(before=before, artifact=evidence,
        transaction=authorization.get("transaction"), issued_at=authorization.get("issuedAt"),
        expires_at=authorization.get("expiresAt"))
    need(baseline["issuedAt"] <= now < baseline["expiresAt"], "node-authorization-v2-expired")
    health = _decode(health_raw, line=True, code="node-authorization-v2-health-format")
    health_at = _age(health, now, HEALTH_MAX_AGE, code="node-authorization-v2-health-stale")
    need(health_raw == registry._bytes({
        **origin, "checkedAt": health_at, "operation": "isolated-health-check",
        "productionChanged": False, "purpose": "odisseu-isolated-candidate-health-v1",
        "sha": SHA, "version": VERSION, "sourceBuildRun": BUILD, "sourceArtifactZips": _zips(),
        "verified": {s: {"digest": d, "health": "healthy"} for s, d in _digests().items()},
    }) + b"\n", "node-authorization-v2-health-mismatch")
    ref = authorization.get("sigstoreProof")
    need(type(ref) is dict and isinstance(ref.get("workflowCommit"), str)
         and re.fullmatch(r"[0-9a-f]{40}", ref["workflowCommit"]), "node-authorization-v2-proof-ref")
    proof_ref = {"workflow": WORKFLOW, "sourceRef": REF, "workflowCommit": ref["workflowCommit"],
                 "subjectSha256": _hash(health_raw)}
    ready = _decode(readiness_raw, line=False, code="node-authorization-v2-ready-format")
    ready_at = _age(ready, now, READY_MAX_AGE, code="node-authorization-v2-ready-stale")
    need(readiness_raw == registry._bytes({
        **origin, "checkedAt": ready_at, "expiresAt": ready_at + READY_MAX_AGE,
        "purpose": "odisseu-link-executor-readiness-v1", "sha": SHA, "version": VERSION,
        "images": expected_images, "deployStarted": False, **{k: True for k in DEPS},
    }), "node-authorization-v2-ready-mismatch")
    expected = {**baseline, "purpose": PURPOSE, "candidateVersion": VERSION,
                "candidateSha": SHA, "candidateImages": expected_images,
                "manifestSha256": MANIFEST, "sigstoreProof": proof_ref,
                "readinessSha256": _hash(readiness_raw)}
    raw = registry._bytes(expected)
    need(registry._bytes(authorization) == raw, "node-authorization-v2-fields-mismatch")
    need(attest_health(health_raw, health_bundle, **proof_ref, now=now) is True,
         "node-authorization-v2-sigstore-unverified")
    need(authenticate_readiness(readiness_raw, readiness_envelope) is True,
         "node-authorization-v2-executor-untrusted")
    need(verify_operator_signature(raw, signature) is True, "node-authorization-v2-operator-invalid")
    need(held() is True and holders() is True and read_origin() == before, "node-authorization-v2-origin-drift")
    ended = clock()
    need(type(ended) is int and now <= ended < min(baseline["expiresAt"],
         health_at + HEALTH_MAX_AGE, ready_at + READY_MAX_AGE), "node-authorization-v2-expired")
    return True
