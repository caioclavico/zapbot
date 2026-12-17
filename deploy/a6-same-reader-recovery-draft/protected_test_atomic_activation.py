"""Test-only authenticated activation snapshot and journaled atomic publish.

This module has no CLI, Docker operations, production fallback or unit hooks.
"""
import base64
import os
import tempfile
from pathlib import Path

import environment_acceptance as a
from protected_test_role_transition import BINDING, ROLE_PINS, Signed, _hex, _signed

DOMAIN = b"odisseu/a6/test-atomic-origin-activation/v1\n"
CONSUMERS = frozenset({"registered-update", "first-open", "opener", "baseline", "recovery"})
KEYS = {"kind", "environment", "state", "transaction", "role", "roleSig",
        "roleSha256", "journalSha256", "environmentId", "generation", "manifestSha256",
        "credentialsSha256", "previousActivationSha256", "nextActivationSha256"}


def encode(signed):
    return a.enc({k:base64.b64encode(v).decode("ascii")
                  for k,v in (("raw", signed.raw), ("sig", signed.sig))})


def unpack(raw, issuer):
    box = a.obj(raw)
    a.need(box.keys() == {"raw", "sig"}, "test-activation-envelope-malformed")
    signed = Signed(base64.b64decode(box["raw"],validate=True),
                    base64.b64decode(box["sig"],validate=True))
    a.need(raw == encode(signed), "test-activation-envelope-not-canonical")
    a.verify_signature(DOMAIN + signed.raw, signed.sig, issuer)
    p = a.obj(signed.raw)
    a.need(p.keys() == KEYS and a.enc(p) == signed.raw and
           p["kind"] == "TEST_ATOMIC_ORIGIN_ACTIVATION_V1" and p["environment"] == "test" and
           p["state"] in {"ready", "pending"} and
           all(_hex(p[k]) for k in KEYS - {"kind","environment","state","role","roleSig",
                                          "previousActivationSha256","nextActivationSha256"}) and
           _hex(p["previousActivationSha256"]) and
           ((p["state"] == "pending" and _hex(p["nextActivationSha256"])) or
            (p["state"] == "ready" and p["nextActivationSha256"] is None)),
           "test-activation-payload-malformed")
    role = Signed(base64.b64decode(p["role"],validate=True),
                  base64.b64decode(p["roleSig"],validate=True))
    active = _signed(BINDING, role.raw, role.sig, issuer, "TEST_ORIGIN_ROLE_BINDING_V1", ROLE_PINS)
    a.need(role.digest() == p["roleSha256"] and
           all(active[k] == p[k] for k in ("journalSha256","environmentId","generation",
                                          "manifestSha256","credentialsSha256")),
           "test-activation-role-and-release-divergent")
    return p, active


def read_consumer(consumer, *, read_active, read_validated_generation, read_object, normalized_digest,
                  journal, issuer, issuer_sha, expected):
    """Pure reader; never waits for the dispatch lock or reads legacy role files."""
    a.need(consumer in CONSUMERS and a.sha(issuer) == issuer_sha,
           "test-activation-unknown-reader-or-issuer")
    original = a.obj(journal)
    frame = read_active()
    snapshot, role = unpack(frame,issuer)
    a.need(snapshot["state"] == "ready" and original["environment"] == "test" and
           snapshot["environmentId"] == original["environmentId"] and
           snapshot["journalSha256"] == a.sha(journal) and
           all(role[k] == expected[k] for k in ROLE_PINS),
           "test-activation-pending-journal-or-request-divergent")
    verified = read_validated_generation(role["generation"])
    a.need(verified["manifestSha256"] == role["manifestSha256"] and
           verified["credentialsSha256"] == role["credentialsSha256"] and
           verified["enrolledObjectId"] == role["objectId"],
           "test-activation-installed-generation-divergent")
    row = read_object(role["objectId"])
    a.need(row["Id"] == role["objectId"] and row["Image"] == "sha256:"+role["imageDigest"] and
           normalized_digest(row,verified["bridgeId"]) == role["definitionSha256"] and
           frame == read_active(),"test-activation-live-object-or-pointer-drift")
    return role


def _write_atomically(path, expected, replacement):
    # read/write checked root-owned paths by fixed service; only writer has
    # the shared dispatch lock. File is one envelope including its signature.
    a.private_dir(path.parent)
    fd,name = tempfile.mkstemp(prefix=".activation-",dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as f:
            f.write(replacement); f.flush(); os.fsync(f.fileno())
        a.need(a.private(path, 65536)==expected,"test-activation-writer-cas-divergent")
        os.replace(name,path)
        directory = os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        Path(name).unlink(missing_ok=True)


def _transition(book, base, pending, target, issuer, issuer_sha, journal):
    a.need(book.locked and book.root == a.ROOT/"genesis"/"same-node-dispatch" and
           a.sha(issuer) == issuer_sha,"test-activation-publisher-lock-or-issuer")
    old, old_role = unpack(base,issuer)
    intermediate, candidate_role = unpack(pending,issuer)
    new, new_role = unpack(target,issuer)
    j=a.obj(journal)
    a.need(j["environment"] == "test" and all(v["environmentId"] == j["environmentId"] and
           v["journalSha256"] == a.sha(journal) for v in (old,intermediate,new)) and
           (old["state"],intermediate["state"],new["state"]) == ("ready","pending","ready") and
           candidate_role == new_role and intermediate["roleSha256"] == new["roleSha256"] and
           intermediate["previousActivationSha256"] == new["previousActivationSha256"] == a.sha(base) and
           intermediate["nextActivationSha256"] == a.sha(target) and
           intermediate["transaction"] == new["transaction"] != old["transaction"] and
           all(old_role[k] != new_role[k] for k in ("generation","manifestSha256","credentialsSha256")),
           "test-activation-transaction-lineage-divergent")
    mark = {"base":a.sha(base),"pending":a.sha(pending),"target":a.sha(target)}
    return "activation."+new["transaction"],mark


def publish(book, base, pending, target, *, issuer, issuer_sha, journal, stage_reviewed_install,
            verify_before_begin, verify_target):
    """Internal writer. Caller must have verified the signed stopped-role transition."""
    with book.lock():
        key, mark = _transition(book,base,pending,target,issuer,issuer_sha,journal)
        path=a.ROOT/"genesis"/"activation"
        a.need(book.get(key+".reserved") is None and a.private(path,65536)==base and
               verify_before_begin() is True,"test-activation-not-fresh-or-safe")
        book.put(key+".reserved",mark)
        _write_atomically(path,base,pending)
        stage_reviewed_install()
        a.need(verify_target() is True,"test-activation-candidate-unverified")
        _write_atomically(path,pending,target)
        book.put(key+".committed",mark)


def reconcile(book, base, pending, target, *, issuer, issuer_sha, journal, verify_base_restored,
              verify_target, restore_install):
    """Never repeat staging. Authenticate the observed frame and validate any restore."""
    with book.lock():
        key, mark = _transition(book,base,pending,target,issuer,issuer_sha,journal)
        path=a.ROOT/"genesis"/"activation"
        a.need(book.get(key+".reserved")==mark and book.get(key+".committed") is None and
               book.get(key+".restored") is None,"test-activation-no-unresolved-publication")
        current=a.private(path,65536)
        if current == target:
            a.need(verify_target() is True,"test-activation-observed-target-divergent")
            book.put(key+".committed",mark)
            return "committed-observed"
        a.need(current in (base,pending),"test-activation-unrecognized-frame")
        if current == pending:
            # restore_install must itself reconcile its effects, not replay
            # any uncertain action; keep the pending barrier until readback.
            restore_install()
        a.need(verify_base_restored() is True,"test-activation-no-verified-base")
        if current == pending:
            _write_atomically(path,pending,base)
        book.put(key+".restored",mark)
        return "restored-observed"
