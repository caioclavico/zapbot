"""Synthetic-only, non-operational authenticated framed-stream reader.

Bridges the #337 AES-GCM envelope and length-framed source observations.
There is no file/DB/network/CLI/real importer, source authorization, or
transaction callback. Caller retains independent immutable synthetic contract.
The existing 16 MiB total envelope bound deliberately remains in force.
"""
from dataclasses import dataclass, asdict
import hashlib
import json
import re
import struct

from cryptography.exceptions import InvalidTag
import manifest as envelope


FORMAT = "odisseu-synthetic-rehearsal-framed-edn-v1"
MAX_TX = 1024
MAX_FRAME = 16 * 1024 * 1024
TARGETS = {"core": "odisseu-synthetic-rehearsal-core", "platform": "odisseu-synthetic-rehearsal-platform"}


class Refused(ValueError):
    pass


def need(ok):
    if not ok:
        raise Refused("synthetic-import-refused")


def hexsha(v):
    return type(v) is str and bool(re.fullmatch(r"[a-f0-9]{64}", v))


@dataclass(frozen=True)
class Contract:
    export_id: str
    db_kind: str
    source_identity_sha256: str
    source_proof_sha256: str
    source_kernel_sha256: str
    bootstrap_sha256: str
    log_sha256: str
    current_sha256: str
    history_sha256: str
    first_t: int
    end_exclusive: int
    transaction_count: int
    canonical_bytes: int
    native_datoms: int
    projected_history_count: int
    target_db: str
    target_storage: str
    target_identity_sha256: str


def contract_bytes(c):
    need(type(c) is Contract and type(c.export_id) is str
         and bool(re.fullmatch(r"synthetic-import-[a-f0-9]{32}", c.export_id)))
    need(c.db_kind in TARGETS and c.target_db == TARGETS[c.db_kind]
         and c.target_storage == "synthetic-rehearsal-isolated")
    need(all(hexsha(getattr(c, k)) for k in ("source_identity_sha256", "source_proof_sha256",
              "source_kernel_sha256", "bootstrap_sha256", "log_sha256", "current_sha256", "history_sha256",
              "target_identity_sha256")))
    nums = (c.first_t, c.end_exclusive, c.transaction_count, c.canonical_bytes,
            c.native_datoms, c.projected_history_count)
    need(all(type(x) is int and 0 < x < 2**63 for x in nums))
    need(c.first_t < c.end_exclusive and c.transaction_count <= min(MAX_TX, c.end_exclusive-c.first_t))
    need(c.projected_history_count <= c.native_datoms <= 65536
         and c.native_datoms-c.projected_history_count <= 1)
    need(c.canonical_bytes + 8*c.transaction_count <= envelope.MAX_TOTAL_BYTES)
    return envelope._canonical({"format": FORMAT, **asdict(c)})


def scope_for(c):
    """AAD binds every independently approved contract field; cursors are bytes."""
    raw = contract_bytes(c)
    return envelope.Scope(c.export_id, hashlib.sha256(raw).hexdigest(), 0,
                          c.canonical_bytes + 8*c.transaction_count)


def _manifest(c, p, key):
    scope = scope_for(c)
    ctx, aes = envelope._scope(scope), envelope._key(key)
    used = set()
    envelope._check_packet(p, envelope.MAX_MANIFEST_BYTES, used)
    raw = aes.decrypt(p.nonce, p.ciphertext, envelope._aad(ctx, "manifest"))
    need(len(raw) <= envelope.MAX_MANIFEST_BYTES)
    doc = json.loads(raw)
    need(type(doc) is dict and set(doc) == {"format", "scope", "chunks", "totalBytes", "streamSha256"}
         and doc["format"] == envelope.FORMAT and envelope._canonical(doc["scope"]) == envelope._canonical(ctx)
         and type(doc["totalBytes"]) is int and doc["totalBytes"] == scope.end and doc["streamSha256"] == c.log_sha256
         and type(doc["chunks"]) is list and 0 < len(doc["chunks"]) <= envelope.MAX_CHUNKS)
    need(raw == envelope._canonical(doc))
    cursor = 0
    for seq, entry in enumerate(doc["chunks"]):
        need(type(entry) is dict and set(entry) == {"seq", "start", "end", "bytes", "sha256", "nonce", "cipherSha256"})
        need(all(type(entry[k]) is int for k in ("seq", "start", "end", "bytes")))
        need(entry["seq"] == seq and entry["start"] == cursor
             and 0 < entry["bytes"] <= envelope.MAX_CHUNK_BYTES and entry["end"] == cursor + entry["bytes"])
        need(hexsha(entry["sha256"]) and hexsha(entry["cipherSha256"])
             and type(entry["nonce"]) is str and bool(re.fullmatch(r"[a-f0-9]{24}", entry["nonce"])))
        nonce = bytes.fromhex(entry["nonce"])
        need(nonce not in used)
        used.add(nonce)
        cursor = entry["end"]
    need(cursor == scope.end)
    return scope, ctx, aes, doc, hashlib.sha256(raw).hexdigest()


def _chunks(ctx, aes, doc, reader):
    """Each pass re-authenticates one bounded chunk; caller cannot alter order."""
    stream = hashlib.sha256()
    total = 0
    for i, entry in enumerate(doc["chunks"]):
        packet = reader(i)
        need(type(packet) is envelope.Packet and type(packet.nonce) is bytes
             and type(packet.ciphertext) is bytes and len(packet.ciphertext) == entry["bytes"]+16
             and packet.nonce.hex() == entry["nonce"]
             and hashlib.sha256(packet.ciphertext).hexdigest() == entry["cipherSha256"])
        raw = aes.decrypt(packet.nonce, packet.ciphertext, envelope._aad(ctx, "chunk", i))
        need(len(raw) == entry["bytes"] and hashlib.sha256(raw).hexdigest() == entry["sha256"])
        stream.update(raw)
        total += len(raw)
        yield raw
    need(total == doc["totalBytes"] and stream.hexdigest() == doc["streamSha256"])


def _frames(c, chunks):
    """One length-framed record buffer, independent of physical chunk boundaries.

    Validates frame length, byte digest and t chronology; full EDN schema/type
    semantics belong to the Clojure decoder, not a Python regex.
    """
    buf = bytearray()
    count = total = 0
    last = None
    pending = None
    for data in chunks:
        buf.extend(data)
        while True:
            if pending is None:
                if len(buf) < 8:
                    break
                pending = struct.unpack(">q", buf[:8])[0]
                del buf[:8]
                need(0 < pending <= MAX_FRAME and total+pending <= c.canonical_bytes)
            if len(buf) < pending:
                break
            raw = bytes(buf[:pending])
            del buf[:pending]
            pending = None
            match = re.match(rb"^\[([1-9][0-9]{0,18}) ", raw)
            need(match is not None)
            t = int(match.group(1))
            need(c.first_t <= t < c.end_exclusive and (last is None or last < t))
            need(last is not None or t == c.first_t)
            last = t
            count += 1
            total += len(raw)
            need(count <= c.transaction_count)
            yield raw
    need(pending is None and not buf and count == c.transaction_count
         and total == c.canonical_bytes and last == c.end_exclusive-1)


def verify_envelope(c, manifest_packet, reader, key):
    """No frame or receipt exposed until entire first pass authenticates."""
    try:
        _, ctx, aes, doc, manifest_hash = _manifest(c, manifest_packet, key)
        for _ in _frames(c, _chunks(ctx, aes, doc, reader)):
            pass
        return {"status": "SYNTHETIC_FRAMED_ENVELOPE_VERIFIED_NO_AUTHORITY",
                "contractSha256": hashlib.sha256(contract_bytes(c)).hexdigest(),
                "manifestSha256": manifest_hash,
                "frameCount": c.transaction_count}
    except (InvalidTag, ValueError, TypeError, KeyError, IndexError, RecursionError, OSError, AttributeError, struct.error):
        raise Refused("synthetic-import-refused") from None


def iter_verified_frames(c, manifest_packet, reader, key):
    """Two passes. Intended only for the pure typed decoder, never for DB writes.

    First pass is complete before yielding any record; second independently
    checks each immutable authenticated chunk and framing. A later failure is
    terminal and cannot yield a completion receipt. No replay/resume here.
    """
    verify_envelope(c, manifest_packet, reader, key)
    try:
        _, ctx, aes, doc, _ = _manifest(c, manifest_packet, key)
        yield from _frames(c, _chunks(ctx, aes, doc, reader))
    except (InvalidTag, ValueError, TypeError, KeyError, IndexError, RecursionError, OSError, AttributeError, struct.error):
        raise Refused("synthetic-import-refused") from None
