"""Read-only validation of the two protected inputs for inert reader staging.

This module issues neither credentials nor approval. The protected context
must be supplied by official enrollment, not by the caller or the CI.
"""
import json
import os
from pathlib import Path
import re
import stat

from enrollment_profile import RELEASE, PREVIEW, need, paired, protected_bytes

SCOPE_CONTEXT = Path("/etc/odisseu-a6/first-origin-scope-context.json")
KEY_DIRECTORY = Path("/etc/odisseu-a6/scope-reader-secrets")
KEY_NAME = "release-scope-reader-1a9b909.key"
WINDOW = "odisseu-v0230-ec0c73e-20261211"
JVM = "sha256:310d507bd1b1cfe8d5a7f086824e77ea2517ba2246bd1d42617d59624c70a583"
APPROVED_TEXT = "7384cb660227bae9ea6e1b11fb2bc9969588c6380ef18b7a33fee254b44e6867"
CANDIDATE_FIELDS = ("window", "origin", "releaseSha", "nodeDigest", "jvmDigest", "preview")
HEX = re.compile(r"[0-9a-f]{64}\Z")


def verify_context(raw, candidate_digest, official_origin):
    doc = json.loads(raw, object_pairs_hook=paired)
    need(type(doc) is dict and
         set(doc) == {*CANDIDATE_FIELDS, "version", "approvedTextSha256"},
         "scope-stage-context-schema")
    need(isinstance(official_origin, str) and HEX.fullmatch(official_origin)
         and official_origin != "0" * 64 and doc["origin"] == official_origin,
         "scope-stage-origin-mismatch")
    need(isinstance(candidate_digest, str)
         and re.fullmatch(r"sha256:[0-9a-f]{64}", candidate_digest)
         and doc["window"] == WINDOW and doc["releaseSha"] == RELEASE
         and doc["version"] == "0.23.1" and doc["nodeDigest"] == candidate_digest
         and doc["jvmDigest"] == JVM and doc["preview"] == PREVIEW
         and doc["approvedTextSha256"] == APPROVED_TEXT,
         "scope-stage-release-or-approval-mismatch")
    return tuple(doc[k] for k in CANDIDATE_FIELDS)


def _check_key(st):
    need(stat.S_ISREG(st.st_mode) and (st.st_uid, st.st_gid) == (1000, 1000)
         and stat.S_IMODE(st.st_mode) == 0o400 and st.st_nlink == 1 and st.st_size == 32,
         "scope-stage-key-metadata")


def _identity(st):
    return (st.st_dev, st.st_ino, st.st_uid, st.st_gid, st.st_mode, st.st_nlink,
            st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def verify_key():
    # Do not read, print, hash, generate, or copy the credential.
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW
    try:
        d = os.open("/", flags)
        try:
            for component in KEY_DIRECTORY.parts[1:]:
                new_d = os.open(component, flags, dir_fd=d)
                os.close(d)
                d = new_d
                ds = os.fstat(d)
                need(ds.st_uid == 0 and not ds.st_mode & 0o022,
                     "scope-stage-key-parent-unprotected")
            ds = os.fstat(d)
            need(not ds.st_mode & 0o077, "scope-stage-key-parent-not-private")
            # Linux O_PATH pins identity without opening secret contents.
            fd = os.open(KEY_NAME, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=d)
            try:
                pinned = os.fstat(fd)
                _check_key(pinned)
                after = os.stat(KEY_NAME, dir_fd=d, follow_symlinks=False)
                need(_identity(pinned) == _identity(after) and
                     _identity(ds) == _identity(KEY_DIRECTORY.lstat()),
                     "scope-stage-key-drift")
                return _identity(pinned)
            finally:
                os.close(fd)
        finally:
            os.close(d)
    except FileNotFoundError:
        raise ValueError("scope-stage-reader-key-not-provisioned") from None


def official_origin():
    # These are the installed official routines, not inputs from the caller.
    import a6_post_v3_backup as post
    import a6_node_reader_maintenance_profile as incumbent
    p = post.plan(WINDOW)
    need(p["imageSha"] == incumbent.SOURCE and all(
        p[role + "Digest"] == incumbent.EXPECTED[role][0]
        for role in ("node", "jvm", "rollbackNode", "rollbackJvm")),
        "scope-stage-incumbent-plan-mismatch")
    return post.digest(p)


def read_context(candidate_digest):
    try:
        raw = protected_bytes(SCOPE_CONTEXT, 4096, 0o600)
    except FileNotFoundError:
        raise ValueError("scope-stage-official-context-not-enrolled") from None
    return verify_context(raw, candidate_digest, official_origin())


def verify_cold_backup():
    # Call only during staging, before anyone starts the short signing window.
    import a6_root_backup
    from a6_node_reader_maintenance_official import official_lock
    from a6_operational_window import github_hold
    with official_lock() as held:
        hold = github_hold()
        need(hold.read() == "true" and held(), "scope-stage-origin-not-guarded")
        before = official_origin()
        backup = a6_root_backup.status(WINDOW)
        digest = backup.get("manifestSha256")
        need(backup.get("manifestVerified") is True and backup.get("restoreIsolated") is True
             and isinstance(digest, str) and HEX.fullmatch(digest) and digest != "0" * 64,
             "scope-stage-backup-not-verified")
        need(held() and hold.read() == "true" and official_origin() == before,
             "scope-stage-origin-changed")
        return before, digest


def scope_environment(identity):
    from create_stopped_spec import EXPECTED_SCOPE
    fields = ("SOURCE_WINDOW", "SOURCE_PLAN_HASH", "TARGET_SHA", "TARGET_NODE", "TARGET_JVM", "PREVIEW")
    return {**EXPECTED_SCOPE, **{"ODISSEU_RELEASE_SCOPE_" + field: value
                               for field, value in zip(fields, identity, strict=True)}}


def runtime_scope_matches(entries, expected):
    seen = {}
    if type(entries) is not list:
        return False
    for line in entries:
        if type(line) is not str:
            return False
        name, sep, value = line.partition("=")
        if name.startswith("ODISSEU_RELEASE_SCOPE_"):
            if not sep or name in seen:
                return False
            seen[name] = value
    return seen == expected


def prepare_stopped_reader(*, observed, binding, candidate_digest):
    """Build in memory only; never import, create, start or write."""
    from create_stopped_spec import staging_spec
    before = read_context(candidate_digest)
    key = verify_key()
    origin, manifest = verify_cold_backup()
    need(origin == before[1] and read_context(candidate_digest) == before
         and verify_key() == key, "scope-stage-input-changed")

    env = scope_environment(before)
    name, spec = staging_spec(observed=observed, role="reader", binding=binding,
                              scope=env, scope_binding_verified=lambda: True)
    return name, spec, {"backupManifestSha256": manifest, "productionAdmitted": False,
                        "actionsExecuted": False}
