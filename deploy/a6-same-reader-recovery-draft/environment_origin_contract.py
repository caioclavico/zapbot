"""Draft origin contract. Does not register, install, sign or activate a generation."""
import hashlib
import json
import re
from pathlib import PurePosixPath

BINDING = "guarded/reconciliation-binding.json"
HEX = re.compile(r"[a-f0-9]{64}\Z")
TX = re.compile(r"[a-f0-9]{48}\Z")


def require(test, reason):
    if not test:
        raise ValueError(reason)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def mapping(raw):
    def unique(items):
        result = dict(items)
        require(len(result) == len(items), "origin-duplicate-field")
        return result
    obj = json.loads(raw, object_pairs_hook=unique)
    require(isinstance(obj, dict), "origin-record-not-object")
    return obj


def partition(reviewed, generated):
    """Inputs come from the protected, independently reviewed inventory."""
    require(BINDING in generated and generated <= reviewed.keys(), "origin-generated-members")
    require(all(isinstance(n, str) and not n.startswith("/") and
                PurePosixPath(n).as_posix() == n and
                ".." not in PurePosixPath(n).parts for n in reviewed),
            "origin-invalid-member")
    return set(reviewed) - generated


def verify_origin(reviewed, generated, files):
    """Verify source bytes/modes; environment records must not be packaged."""
    portable = partition(reviewed, generated)
    require(portable == files.keys(), "origin-package-member-set")
    for name in portable:
        raw, mode = files[name]
        require((digest(raw), mode) == reviewed[name], "origin-source-byte-or-mode-drift")
    return portable


def verify_binding(environment, environment_id, binding, journal, approved_digest,
                   *, previous_production_binding=None):
    """Readback predicate only; trusted supervisor supplies all file bytes and identity.

    Laboratory records use a distinct schema. Production preserves legacy bytes
    and requires both the host-pinned seal and the exact pre-update record.
    """
    require(environment in {"test", "production"} and isinstance(environment_id, str)
            and HEX.fullmatch(environment_id), "origin-environment-untrusted")
    require(isinstance(binding, bytes) and isinstance(journal, bytes)
            and isinstance(approved_digest, str) and HEX.fullmatch(approved_digest)
            and digest(binding) == approved_digest, "origin-binding-seal")
    record, attempt = mapping(binding), mapping(journal)
    tx, request = record.get("transaction"), record.get("requestSha256")
    require(isinstance(tx, str) and TX.fullmatch(tx) and isinstance(request, str)
            and HEX.fullmatch(request) and tx == attempt.get("transaction")
            and request == attempt.get("requestSha256"), "origin-binding-journal-divergent")
    if environment == "test":
        keyset = {"environment", "environmentId", "transaction", "requestSha256", "attemptSha256"}
        require(set(record) == keyset and record["environment"] == attempt.get("environment") == "test"
                and record["environmentId"] == attempt.get("environmentId") == environment_id
                and record["attemptSha256"] == digest(journal) and previous_production_binding is None,
                "origin-binding-test-environment-divergent")
    else:
        require(isinstance(previous_production_binding, bytes)
                and previous_production_binding == binding
                and record.get("environment", "production") == "production"
                and attempt.get("environment", "production") == "production",
                "origin-binding-production-drift")
    return True
