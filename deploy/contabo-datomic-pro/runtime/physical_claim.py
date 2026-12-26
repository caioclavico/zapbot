"""Durable first-holder claim primitive. No activation, signer, or closure API."""
import fcntl
import hashlib
import json
import os
import re
import stat
import uuid
from pathlib import Path

ROOT_JOURNAL = Path("/var/lib/odisseu-pro-physical-claim")
FILE = "first-holder.json"
MAX_BYTES = 4096
FIELDS = frozenset({
    "version", "generation", "host_id", "host_boot_id", "storage_id",
    "source_fence_sha256", "import_proof_sha256", "topology_sha256",
    "instance_id", "lease_id", "writer_container_id", "peer_container_id",
    "pokemon_db_id", "platform_db_id",
})


class ClaimRefused(RuntimeError):
    pass


def _need(ok):
    if not ok:
        raise ClaimRefused("physical_claim_refused")


def _uuid(value):
    try:
        return isinstance(value, str) and str(uuid.UUID(value)) == value
    except (ValueError, TypeError, AttributeError):
        return False


def _id(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,255}", value)


def _sha(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value)


def _canonical(claim):
    _need(isinstance(claim, dict) and set(claim) == FIELDS)
    _need(type(claim["version"]) is int and claim["version"] == 1)
    _need(type(claim["generation"]) is int and claim["generation"] == 1)
    _need(all(_uuid(claim[k]) for k in ("host_boot_id", "instance_id", "lease_id")))
    _need(all(_id(claim[k]) for k in ("host_id", "storage_id", "pokemon_db_id", "platform_db_id")))
    _need(all(_sha(claim[k]) for k in ("source_fence_sha256", "import_proof_sha256",
                                      "topology_sha256", "writer_container_id", "peer_container_id")))
    _need(claim["writer_container_id"] != claim["peer_container_id"])
    _need(claim["instance_id"] != claim["lease_id"])
    _need(claim["pokemon_db_id"].startswith("odisseu-pokemon-"))
    _need(claim["platform_db_id"].startswith("odisseu-platform-"))
    return (json.dumps(claim, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n").encode("ascii")


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        _need(key not in result)
        result[key] = value
    return result


def _checked_dir(path, owner):
    try:
        p = Path(path)
        _need(p.is_absolute() and p.resolve(strict=True) == p)
        fd = os.open(p, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        s = os.fstat(fd)
        if not (stat.S_ISDIR(s.st_mode) and s.st_uid == owner and stat.S_IMODE(s.st_mode) == 0o700):
            os.close(fd)
            raise ClaimRefused("physical_claim_refused")
        return fd
    except (OSError, RuntimeError):
        raise ClaimRefused("physical_claim_refused") from None


def _read_existing(dfd, owner):
    try:
        fd = os.open(FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dfd)
    except FileNotFoundError:
        return None
    except OSError:
        raise ClaimRefused("physical_claim_refused") from None
    try:
        s = os.fstat(fd)
        _need(stat.S_ISREG(s.st_mode) and s.st_uid == owner and s.st_nlink == 1
              and stat.S_IMODE(s.st_mode) == 0o600 and 0 < s.st_size <= MAX_BYTES)
        with os.fdopen(fd, "rb", closefd=False) as stream:
            raw = stream.read(MAX_BYTES + 1)
        _need(len(raw) == s.st_size)
        claim = json.loads(raw.decode("ascii"), object_pairs_hook=_unique_keys)
        _need(_canonical(claim) == raw)
        return {"status": "CLAIMED_NO_AUTHORITY", "claim": claim,
                "sha256": hashlib.sha256(raw).hexdigest()}
    except (UnicodeError, ValueError, OSError):
        raise ClaimRefused("physical_claim_refused") from None
    finally:
        os.close(fd)


def _record_first(path, owner, claim):
    """O_EXCL global CAS; partial writes are retained, never erased or retried."""
    raw = _canonical(claim)
    _need(len(raw) <= MAX_BYTES)
    dfd = _checked_dir(path, owner)
    try:
        fcntl.flock(dfd, fcntl.LOCK_EX)
        _need(_read_existing(dfd, owner) is None)
        try:
            fd = os.open(FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o600, dir_fd=dfd)
        except OSError:
            raise ClaimRefused("physical_claim_refused") from None
        try:
            with os.fdopen(fd, "wb", closefd=False) as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(fd)
        finally:
            os.close(fd)
        os.fsync(dfd)
        evidence = _read_existing(dfd, owner)
        _need(evidence and evidence["sha256"] == hashlib.sha256(raw).hexdigest())
        return evidence
    finally:
        os.close(dfd)


def _read_claim(path, owner):
    dfd = _checked_dir(path, owner)
    try:
        # Never return an intact-but-not-yet-durable receipt concurrently with
        # the writer. If a process died before its directory fsync, sync the
        # existing verified file and directory before returning its no-authority
        # record; a partial or malformed file still refuses recovery.
        fcntl.flock(dfd, fcntl.LOCK_SH)
        evidence = _read_existing(dfd, owner)
        if evidence is not None:
            fd = os.open(FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dfd)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
            os.fsync(dfd)
            _need(_read_existing(dfd, owner) == evidence)
        return evidence
    except OSError:
        raise ClaimRefused("physical_claim_refused") from None
    finally:
        os.close(dfd)


def read_root_claim():
    """Read only claim content; synchronize durability before returning receipt."""
    _need(os.geteuid() == 0)
    return _read_claim(ROOT_JOURNAL, 0)


def claim_first_holder(claim):
    """Record intent only, never grant authority, sign, release or mutate host."""
    _need(os.geteuid() == 0)
    return _record_first(ROOT_JOURNAL, 0, claim)


def witness_pins(receipt):
    """Map an immutable first-holder receipt to verifier pins without authority.

    This encoding is not proof that the claim represents an exclusive holder;
    the real independent controller must still verify topology, credential and
    source fence facts, and exclusively own its enrolled signing key.
    """
    _need(isinstance(receipt, dict) and set(receipt) == {"status", "claim", "sha256"}
          and receipt["status"] == "CLAIMED_NO_AUTHORITY")
    claim = receipt["claim"]
    _need(receipt["sha256"] == hashlib.sha256(_canonical(claim)).hexdigest())
    fields = ("host_id", "host_boot_id", "storage_id", "source_fence_sha256",
              "import_proof_sha256", "topology_sha256", "instance_id", "lease_id",
              "generation", "writer_container_id", "peer_container_id",
              "pokemon_db_id", "platform_db_id")
    return {"scope": "contabo", "endpoint": "odisseu-pro-peer:8998",
            "claim-sha256": receipt["sha256"],
            **{k.replace("_", "-"): claim[k] for k in fields}}
