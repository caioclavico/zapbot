"""Code-only target rehearsal admission contract. No Docker/SQL/host operations.

Keys in this module are generated only by the explicitly synthetic fixture
adapter. A future root controller must admit the exact deployment, create the
private journal, provision isolated storage, and independently verify genesis.
No executable CLI, production authority, source data, signing or ACK API.
"""
import hashlib
import json
import os
import re
import stat
import uuid
from pathlib import Path
from cryptography.hazmat.primitives.asymmetric import ed25519, x25519
from cryptography.hazmat.primitives.serialization import Encoding, PrivateFormat, PublicFormat, NoEncryption

SQL_DB = "odisseu_rehearsal"
SQL_ROLE = "datomic_rehearsal"
DBS = {"core": "odisseu-rehearsal-core", "platform": "odisseu-rehearsal-platform"}
VOLUME = "rehearsal_pg"
NETWORK = "rehearsal_storage"
PUBLIC_FORMAT = "odisseu-rehearsal-target-public-v1"

class Refused(ValueError): pass

def need(ok):
    if not ok: raise Refused("rehearsal-target-refused")

def hexsha(x):
    return type(x) is str and bool(re.fullmatch(r"[0-9a-f]{64}", x))

def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii")

def sha(raw): return hashlib.sha256(raw).hexdigest()

def uuid_text(x):
    try: return type(x) is str and str(uuid.UUID(x)) == x
    except (TypeError, ValueError, AttributeError): return False

def uid_private_dir(path):
    p = Path(path)
    need(p.is_absolute() and p.resolve(strict=True) == p)
    s = p.stat()
    need(stat.S_ISDIR(s.st_mode) and s.st_uid == os.geteuid() and stat.S_IMODE(s.st_mode) == 0o700)
    return p

def write_once(dirfd, name, raw):
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=dirfd)
    with os.fdopen(fd, "wb") as f:
        f.write(raw); f.flush(); os.fsync(f.fileno())
    os.fsync(dirfd)

def make_synthetic_fixture_keys(path, attempt, sender_raw32, sender_pin):
    """Fixture only; caller-created 0700 dir, exactly one first claim.
    Returns public raw32 hex and fingerprints; private key bytes never returned.
    No real root-journal adapter or operational signer is provided.
    """
    path = uid_private_dir(path)
    need(path.name.startswith("synthetic-target-") and uuid_text(attempt)
         and type(sender_raw32) is bytes and len(sender_raw32) == 32
         and hexsha(sender_pin) and sha(sender_raw32) == sender_pin)
    ed25519.Ed25519PublicKey.from_public_bytes(sender_raw32)
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        # Claim before generation; any partial failure stays permanently occupied.
        need(not os.listdir(fd))
        write_once(fd, "attempt.json", canonical({"attempt": attempt, "scope": "synthetic-only", "sender_pin": sender_pin}))
        recipient = x25519.X25519PrivateKey.generate()
        ack = ed25519.Ed25519PrivateKey.generate()
        pub = {}
        for label, key in (("recipient", recipient), ("ack", ack)):
            raw = key.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
            write_once(fd, label+".private", raw)
            public = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
            pub[label+"_raw32_hex"] = public.hex()
            pub[label+"_sha256"] = sha(public)
        result = {"format": PUBLIC_FORMAT, "attempt": attempt, "scope": "synthetic-only", "sender_sha256": sender_pin,
                  **pub, "authority": False}
        write_once(fd, "public.json", canonical(result))
        return result
    finally: os.close(fd)

def verify_target_identity(attempt, infrastructure, kind, native, client):
    """Return a deterministic identity commitment, not a bootstrap/lease proof.
    Accept only trusted independent fixture observations, not arbitrary external
    data: operational admission will need to bind immutable attestation itself.
    """
    need(uuid_text(attempt) and kind in DBS)
    need(type(infrastructure) is dict and set(infrastructure) ==
         {"project", "volume", "network_id", "postgres_id", "transactor_id", "peer_id", "sql_db", "sql_role"})
    project = "odisseu-rehearsal-" + attempt
    need(infrastructure["project"] == project and infrastructure["volume"] == project+"_"+VOLUME
         and infrastructure["sql_db"] == SQL_DB and infrastructure["sql_role"] == SQL_ROLE
         and all(hexsha(infrastructure[k]) for k in ("network_id", "postgres_id", "transactor_id", "peer_id"))
         and len({infrastructure[k] for k in ("network_id", "postgres_id", "transactor_id", "peer_id")}) == 4)
    need(type(native) is dict and set(native) == {"name", "id", "basis", "bootstrap_sha256", "datoms", "log_count"})
    need(type(client) is dict and set(client) == {"conn_name", "db_name", "conn_id", "db_id", "basis"})
    name = DBS[kind]
    need(native["name"] == name and type(native["id"]) is str and native["id"].startswith(name+"-")
         and bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,255}",native["id"]))
         and len(native["id"])>len(name)+1 and type(native["basis"]) is int and native["basis"] > 0
         and hexsha(native["bootstrap_sha256"]) and native["datoms"] == 272 and native["log_count"] == 0
         and client["conn_name"] == client["db_name"] == name
         and client["conn_id"] == client["db_id"] == native["id"]
         and type(client["basis"]) is int and client["basis"] == native["basis"])
    payload = {"format": PUBLIC_FORMAT, "attempt": attempt, "infrastructure": infrastructure,
               "kind": kind, "native": native, "client": client}
    return {"target_identity_sha256": sha(canonical(payload)), "kind": kind,
            "authority": False, "identity_verified_only": True}

def verify_pair(attempt, infrastructure, observations):
    need(type(observations) is dict and set(observations) == set(DBS))
    result = {k: verify_target_identity(attempt, infrastructure, k, v["native"], v["client"]) for k,v in observations.items()}
    need(len({x["target_identity_sha256"] for x in result.values()}) == 2)
    return result

SCOPE_KEYS = {"export_id", "db_kind", "source_identity_sha256", "source_proof_sha256",
              "source_kernel_sha256", "bootstrap_sha256", "first_t", "basis_t",
              "target_identity_sha256", "recipient_key_id_sha256"}

def verify_export_scope(observed, expected, identity, recipient_pins, sender_raw32):
    """Pure scope/pin comparison before invoking existing v2 envelope verifier.

    This does not authenticate the signature/ciphertext; caller must use the
    already-reviewed recipient reader with exactly these independently pinned
    inputs and verify the checkpoint. All fixture receipts are non-authority.
    """
    need(type(expected) is dict and type(observed) is dict and set(expected) == set(observed) == SCOPE_KEYS)
    need(expected == observed and type(expected["export_id"]) is str and
         bool(re.fullmatch(r"[a-f0-9]{32}", expected["export_id"])))
    need(expected["db_kind"] in DBS and expected["db_kind"] == identity["kind"]
         and identity["authority"] is False
         and expected["target_identity_sha256"] == identity["target_identity_sha256"])
    need(all(hexsha(expected[k]) for k in SCOPE_KEYS if k.endswith("_sha256")))
    need(type(expected["first_t"]) is int and type(expected["basis_t"]) is int
         and 0 < expected["first_t"] <= expected["basis_t"] < 2**63-1)
    need(recipient_pins["authority"] is False and recipient_pins["scope"] == "synthetic-only")
    need(expected["recipient_key_id_sha256"] == recipient_pins["recipient_sha256"]
         and sha(bytes.fromhex(recipient_pins["recipient_raw32_hex"])) == recipient_pins["recipient_sha256"])
    need(type(sender_raw32) is bytes and len(sender_raw32) == 32
         and sha(sender_raw32) == recipient_pins["sender_sha256"])
    return {"scope_sha256": sha(canonical(expected)), "status": "SCOPE_PIN_MATCH_NO_AUTHORITY"}
