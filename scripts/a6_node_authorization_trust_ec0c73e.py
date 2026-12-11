"""Concrete, verify-only trust adapters for the ec0c73e authorization contract.

This module is not a service or an execution entrypoint. It does not sign,
submit or persist anything. Missing enrollment/evidence fails closed.
"""
import base64
import binascii
import hashlib
import json
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import time

import a6_link_health_ec0c73e as health
import a6_node_authorization_ec0c73e as contract
import a6_node_operational_registry as registry

# Independently confirmed from the hosted health run, not from a request.
HEALTH_WORKFLOW_COMMIT = "41d80620d6ceabdf64ec141096cc11b134aa69de"
EXECUTOR_KEY = Path("/etc/odisseu-a6/node-v2-link-executor-ed25519.der")
# Public SPKI and runner fingerprints from the production panel enrollment.
EXECUTOR_SPKI_SHA256 = "211569312d364e0f58055f24917ea8cc7f738110edff91cd3054090b82e04eb5"
RUNNER_SHA256 = "018dc816c2816c8cffb08b93ce2a499db38647b9653cc3068c8359b6d645ea7f"
OPERATOR_SPKI_SHA256 = "b139e5672d503d4383e78740ed7fb40d06765f2a458947a1644e66040b96a396"
GH = Path("/usr/bin/gh")
PATH = "/api/window-link/executor-readiness"


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _read_enrolled_key(path, digest):
    path = registry._trusted(path, 0o444, stat.S_ISREG)
    with path.open("rb") as f:
        raw = f.read(45)
    if (len(raw) != 44 or not raw.startswith(bytes.fromhex("302a300506032b6570032100"))
            or _sha(raw) != digest):
        raise ValueError("node-authorization-v2-key-not-enrolled")
    return raw


def _sigstore(raw, bundle, *, workflow, sourceRef, workflowCommit, subjectSha256, now):
    return _sigstore_with_gh(raw, bundle, workflow=workflow, sourceRef=sourceRef,
                             workflowCommit=workflowCommit, subjectSha256=subjectSha256, now=now,
                             gh_path=GH)


def _sigstore_with_gh(raw, bundle, *, workflow, sourceRef, workflowCommit, subjectSha256, now, gh_path):
    if (workflow != contract.WORKFLOW or sourceRef != contract.REF
            or workflowCommit != HEALTH_WORKFLOW_COMMIT or _sha(raw) != subjectSha256
            or type(bundle) is not bytes or not 0 < len(bundle) <= 262144):
        return False
    # Snapshot exact bytes before handing files to gh; input cannot replace them.
    try:
        with tempfile.TemporaryDirectory(prefix="node-v2-sigstore-") as folder:
            receipt, proof = (Path(folder) / name for name in ("receipt.json", "bundle.json"))
            receipt.write_bytes(raw)
            proof.write_bytes(bundle)
            gh = registry._trusted(gh_path, 0o755, stat.S_ISREG)
            evidence = health.verified(receipt, proof, HEALTH_WORKFLOW_COMMIT, now=now,
                                       gh_executable=gh)
        return evidence == json.loads(raw)
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def _executor_message(raw, envelope, *, now, body_limit=4096):
    """Bind the authenticated transport bytes to the exact canonical v2 receipt."""
    expected = {"method", "path", "runner", "stamp", "nonce", "signature", "body"}
    if type(envelope) is not dict or set(envelope) != expected:
        raise ValueError("node-authorization-v2-executor-envelope")
    method, path, runner, stamp, nonce, sig, body = (
        envelope[k] for k in ("method", "path", "runner", "stamp", "nonce", "signature", "body"))
    if (method != "POST" or path != PATH or type(body) is not bytes or not 0 < len(body) <= body_limit
            or not all(type(x) is str for x in (runner, stamp, nonce, sig))
            or not re.fullmatch(r"[a-zA-Z0-9_-]{8,128}", runner)
            or _sha(runner.encode("ascii")) != RUNNER_SHA256
            or not re.fullmatch(r"[0-9]{10}", stamp) or abs(now - int(stamp)) > 25
            or not re.fullmatch(r"[a-f0-9]{48}", nonce)
            or not re.fullmatch(r"[a-zA-Z0-9_-]{86}", sig)):
        raise ValueError("node-authorization-v2-executor-envelope")

    def reject_duplicate(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("node-authorization-v2-executor-duplicate-field")
        return result

    data = json.loads(body.decode("utf-8"), object_pairs_hook=reject_duplicate)
    if registry._bytes(data) != raw:
        raise ValueError("node-authorization-v2-executor-body")
    signature = base64.b64decode(sig + "==", altchars=b"-_", validate=True)
    if len(signature) != 64 or base64.urlsafe_b64encode(signature).decode().rstrip("=") != sig:
        raise ValueError("node-authorization-v2-executor-signature")
    message = "\n".join(("odisseu-link-vm-transport-v1", "POST " + PATH, runner,
                          stamp, nonce, _sha(body), "")).encode("ascii")
    return message, signature


def _executor_signature(raw, envelope, *, body_limit=4096):
    try:
        message, signature = _executor_message(raw, envelope, now=int(time.time()), body_limit=body_limit)
        key = _read_enrolled_key(EXECUTOR_KEY, EXECUTOR_SPKI_SHA256)
        with tempfile.TemporaryDirectory(prefix="node-v2-executor-verify-") as folder:
            key_file, body, sig = (Path(folder) / name for name in ("key.der", "message", "signature"))
            key_file.write_bytes(key)
            body.write_bytes(message)
            sig.write_bytes(signature)
            proc = subprocess.run(["/usr/bin/openssl", "pkeyutl", "-verify", "-pubin",
                     "-keyform", "DER", "-inkey", str(key_file), "-rawin", "-in", str(body),
                     "-sigfile", str(sig)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, timeout=5, check=False)
        return proc.returncode == 0
    except (OSError, ValueError, binascii.Error, subprocess.SubprocessError):
        return False


def _operator_signature(message, sig):
    try:
        _read_enrolled_key(registry.OPERATOR_KEY, OPERATOR_SPKI_SHA256)
        return registry.operator_signature(message, sig) is True
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def verify_with_enrolled_trust(*, authorization, signature, read_origin, held,
                               holders, report, backup, exact_images, artifact, health_raw,
                               health_bundle, readiness_raw, readiness_envelope):
    """Detached verification using real roots and wall time, not a grant.

    Only a trusted caller may supply the already observed origin and preflight
    inputs. This is not a queue handler, and creates no reusable authorization.
    """
    return contract.verify_authorization(
        authorization=authorization, signature=signature, read_origin=read_origin,
        held=held, holders=holders, report=report, backup=backup, exact_images=exact_images,
        artifact=artifact, health_raw=health_raw, health_bundle=health_bundle,
        readiness_raw=readiness_raw, readiness_envelope=readiness_envelope,
        attest_health=_sigstore, authenticate_readiness=_executor_signature,
        verify_operator_signature=_operator_signature, clock=lambda: int(time.time()))
