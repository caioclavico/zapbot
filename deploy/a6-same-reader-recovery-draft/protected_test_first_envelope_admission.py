"""Registration-only admission of the first envelope in the test lane.

Run only from the independently admitted verifier. The staged envelope is
never readable at the active path. This module has no CLI or actuation.
"""
import base64
import os
from pathlib import Path
import tempfile

import environment_acceptance as a
import protected_test_atomic_activation as activation
import protected_test_successor_admission as v1

DOMAIN = b"odisseu/a6/test-first-envelope-registration/v1\n"
TERMINAL = b"odisseu/a6/test-bootstrap-exited-43-observation/v1\n"
ABSENT = a.sha(b"")
KINDS = {"kind": "TEST_FIRST_ENVELOPE_REGISTRATION_V1", "environment": "test",
         "authority": "register-only"}
DIGESTS = {"environmentId", "journalSha256", "baseGeneration", "baseManifestSha256",
           "baseReviewSha256", "baseCommitSha256", "terminalSha256",
           "objectId", "imageDigest", "normalizedDefinitionSha256",
           "targetGeneration", "targetManifestSha256", "envelopeSha256", "transaction"}


def authorize(*, request, signature, envelope, target_manifest, issuer, issuer_pin,
              journal, base_review, base_signature, base_commit, terminal, terminal_signature,
              live):
    """The installed verifier supplies independently read host facts, not inbox claims."""
    a.need(a.sha(issuer) == issuer_pin, "test-first-envelope-issuer-divergent")
    a.verify_signature(DOMAIN + request, signature, issuer)
    q = a.obj(request)
    a.need(a.enc(q) == request and q.keys() == DIGESTS | KINDS.keys()
           and all(q[k] == v for k, v in KINDS.items())
           and all(v1.hex64(q[k]) for k in DIGESTS),
           "test-first-envelope-request-or-authority-divergent")
    j = a.obj(journal)
    b = v1.read_review(base_review, base_signature, issuer, live["environmentId"], journal)
    expected_commit = {"intentSha256": a.sha(a.enc(
        {"record": v1.transaction_record(b, base_review), "commitRequested": True}))}
    a.need(b["commitRequested"] is True and base_commit == a.enc(expected_commit)
           and live["baseRollbackOrFailure"] is False
           and live["baseTransaction"] == b["transaction"]
           and q["baseReviewSha256"] == a.sha(base_review)
           and q["baseCommitSha256"] == a.sha(base_commit)
           and q["journalSha256"] == a.sha(journal)
           and q["environmentId"] == live["environmentId"]
           and q["baseGeneration"] == live["baseGeneration"] == b["candidateGeneration"]
           and q["baseManifestSha256"] == live["baseManifestSha256"] ==
               b["candidate"]["generationManifestSha256"],
           "test-first-envelope-committed-verifier-divergent")
    a.verify_signature(TERMINAL + terminal, terminal_signature, issuer)
    obs = a.obj(terminal)
    a.need(a.enc(obs) == terminal and q["terminalSha256"] == a.sha(terminal)
           and obs == live["terminalObservation"] and obs["environment"] == "test"
           and obs["kind"] == "TEST_BOOTSTRAP_43_TERMINAL_OBSERVATION_V1"
           and obs["environmentId"] == q["environmentId"] and obs["pid"] == 0
           and obs["signedPriorDefinition"] == j["definitionSha256"]
           and obs["observedDefinition"] == q["normalizedDefinitionSha256"]
           and v1.hex64(obs["attempt"]) and obs["attempt"] != q["transaction"]
           and obs["objectId"] == j["objectId"] == live["objectId"] == q["objectId"]
           and obs["actuallyStarted"] is True and obs["exitCode"] == 43
           and obs["noReplay"] is True and all(obs[k] is False for k in
               ("restartAuthorized", "nativeClaimSent", "descriptorSent"))
           and live["terminalReconciled"] is True and live["pendingAttempt"] is False
           and live["running"] is False and live["pid"] == 0 and live["status"] == "exited"
           and live["sessionPresent"] is False and live["pairingPresent"] is False
           and q["imageDigest"] == live["imageDigest"] == j["imageDigest"]
           and q["normalizedDefinitionSha256"] == live["normalizedDefinitionSha256"] ==
               live["expectedNormalizedDefinitionSha256"],
           "test-first-envelope-terminal-object-or-session-divergent")
    frame, role = activation.unpack(envelope, issuer)
    manifest = a.obj(target_manifest)
    a.need(a.enc(manifest) == target_manifest
           and frame["state"] == "ready" and frame["previousActivationSha256"] == ABSENT
           and frame["transaction"] == q["transaction"]
           and frame["environmentId"] == q["environmentId"]
           and frame["journalSha256"] == q["journalSha256"]
           and frame["generation"] == manifest["generation"] == q["targetGeneration"]
           and role["objectId"] == q["objectId"] and role["imageDigest"] == q["imageDigest"]
           and role["definitionSha256"] == q["normalizedDefinitionSha256"]
           and frame["manifestSha256"] == a.sha(target_manifest) == q["targetManifestSha256"]
           and q["envelopeSha256"] == a.sha(envelope)
           and role["objectId"] == manifest["dispatcherContract"]["node"] == manifest["openerContract"]["node"],
           "test-first-envelope-pending-or-target-divergent")
    return q


def _paths(book):
    home = a.ROOT / "genesis"
    a.need(book.locked and book.root == home / "same-node-dispatch",
           "test-first-envelope-protected-lock-required")
    a.private_dir(home)
    return home, home / "activation", home / "registered-first-envelope"


def _sync(home):
    fd = os.open(home, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _record(request, signature, envelope):
    return a.enc({"admission": a.obj(request), "signature": base64.b64encode(signature).decode("ascii"),
                  "envelope": a.obj(envelope)})


def register_only(book, *, read_inputs):
    """Commit one inert registration; a lost response must use observe_only."""
    with book.lock():
        home, active, registry = _paths(book)
        a.need(not os.path.lexists(active) and not os.path.lexists(registry),
               "test-first-envelope-already-present")
        supplied = read_inputs()
        authorize(**supplied)
        record = _record(supplied["request"], supplied["signature"], supplied["envelope"])
        fd, name = tempfile.mkstemp(prefix=".first-envelope-", dir=home)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(record)
                f.flush()
                os.fsync(f.fileno())
            a.need(Path(name).read_bytes() == record and read_inputs() == supplied
                   and not os.path.lexists(active) and not os.path.lexists(registry),
                   "test-first-envelope-prepublish-drift")
            os.rename(name, registry)
            _sync(home)
        finally:
            Path(name).unlink(missing_ok=True)
        return "registered-only"


def observe_only(book, *, request, signature, envelope, issuer, issuer_pin):
    """Read-only acknowledgement reconciliation; never authorizes activation."""
    with book.lock():
        _, active, registry = _paths(book)
        a.need(not os.path.lexists(active), "test-first-envelope-already-active")
        try:
            raw = a.private(registry)
        except FileNotFoundError:
            return "not-registered-observed-no-replay"
        a.need(a.sha(issuer) == issuer_pin, "test-first-envelope-issuer-divergent")
        a.verify_signature(DOMAIN + request, signature, issuer)
        a.need(a.sha(envelope) == a.obj(request)["envelopeSha256"]
               and raw == _record(request, signature, envelope),
               "test-first-envelope-registration-divergent")
        return "registered-observed"


def rollback_registration(book, *, read_inputs):
    """Undo only the exact matching inert record, never an active envelope."""
    with book.lock():
        home, active, registry = _paths(book)
        a.need(not os.path.lexists(active), "test-first-envelope-already-active")
        supplied = read_inputs()
        authorize(**supplied)
        expected = _record(supplied["request"], supplied["signature"], supplied["envelope"])
        a.need(a.private(registry) == expected and read_inputs() == supplied,
               "test-first-envelope-rollback-divergent")
        registry.unlink()
        _sync(home)
        return "registration-restored-absent"
