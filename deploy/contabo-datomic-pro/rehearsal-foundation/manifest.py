"""Synthetic-only authenticated chunk envelope (in-memory, not a migration tool).

Requires cryptography's AESGCM implementation. A caller must supply a fresh,
random 256-bit key for EACH export, and retain Scope independently of the bundle.
No key delivery, recipient identity, storage, CLI, network, or production
authorization is implemented. A valid envelope proves integrity under the key,
not correctness of the source extraction, ownership or authorization. Cursors
are exclusive boundaries from a trusted extractor; actual source continuity
and the final basis must be established independently.
"""
from dataclasses import dataclass
import hashlib
import json
import os
import re

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


FORMAT = "odisseu-synthetic-chunks-aes256gcm-v1"
MAX_CHUNKS = 1024
MAX_CHUNK_BYTES = 1024 * 1024
MAX_TOTAL_BYTES = 16 * 1024 * 1024
MAX_MANIFEST_BYTES = 512 * 1024


class Refused(ValueError):
    """Static refusal; deliberately does not expose source or key material."""


@dataclass(frozen=True)
class Scope:
    export_id: str
    source_id: str
    start: int
    end: int


@dataclass(frozen=True)
class Chunk:
    start: int
    end: int
    data: bytes


@dataclass(frozen=True)
class Packet:
    nonce: bytes
    ciphertext: bytes


@dataclass(frozen=True)
class Bundle:
    manifest: Packet
    chunks: tuple[Packet, ...]


def _need(ok):
    if not ok:
        raise Refused("synthetic-envelope-refused")


def _uint(n):
    return type(n) is int and 0 <= n < 2**63


def _scope(scope):
    _need(type(scope) is Scope)
    for v in (scope.export_id, scope.source_id):
        _need(type(v) is str and re.fullmatch(r"[A-Za-z0-9_-]{1,80}", v))
    _need(_uint(scope.start) and _uint(scope.end) and scope.start < scope.end)
    return {"export": scope.export_id, "source": scope.source_id,
            "start": scope.start, "end": scope.end}


def _key(key):
    _need(type(key) is bytes and len(key) == 32)
    return AESGCM(key)


def _canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, allow_nan=False).encode("ascii")


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _aad(context, kind, seq=None):
    return _canonical({"format": FORMAT, "scope": context,
                       "kind": kind, "seq": seq})


def _packet(aes, data, aad, used):
    # Refuse even an improbable collision inside an export, rather than re-use.
    nonce = os.urandom(12)
    _need(nonce not in used)
    used.add(nonce)
    return Packet(nonce, aes.encrypt(nonce, data, aad))


def _check_packet(packet, allowed, used):
    _need(type(packet) is Packet and type(packet.nonce) is bytes
          and len(packet.nonce) == 12 and type(packet.ciphertext) is bytes
          and 16 < len(packet.ciphertext) <= allowed + 16
          and packet.nonce not in used)
    used.add(packet.nonce)


def _entry(seq, chunk, packet):
    return {"seq": seq, "start": chunk.start, "end": chunk.end,
            "bytes": len(chunk.data), "sha256": _sha(chunk.data),
            "nonce": packet.nonce.hex(), "cipherSha256": _sha(packet.ciphertext)}


def _check_chunk(chunk, cursor):
    _need(type(chunk) is Chunk and _uint(chunk.start) and _uint(chunk.end)
          and chunk.start == cursor and chunk.end > cursor
          and type(chunk.data) is bytes and 0 < len(chunk.data) <= MAX_CHUNK_BYTES)


def _manifest(context, rows, total, digest):
    return {"format": FORMAT, "scope": context, "chunks": rows,
            "totalBytes": total, "streamSha256": digest}


def seal(scope: Scope, chunks: tuple[Chunk, ...], key: bytes) -> Bundle:
    """Seal exact ordered bytes and cursor boundaries plus an encrypted manifest."""
    context, aes = _scope(scope), _key(key)
    _need(type(chunks) is tuple and 0 < len(chunks) <= MAX_CHUNKS)
    used, rows, packets = set(), [], []
    cursor, total, stream = scope.start, 0, hashlib.sha256()
    for seq, chunk in enumerate(chunks):
        _check_chunk(chunk, cursor)
        cursor, total = chunk.end, total + len(chunk.data)
        _need(total <= MAX_TOTAL_BYTES)
        stream.update(chunk.data)
        p = _packet(aes, chunk.data, _aad(context, "chunk", seq), used)
        rows.append(_entry(seq, chunk, p))
        packets.append(p)
    _need(cursor == scope.end)
    raw = _canonical(_manifest(context, rows, total, stream.hexdigest()))
    _need(len(raw) <= MAX_MANIFEST_BYTES)
    return Bundle(_packet(aes, raw, _aad(context, "manifest"), used), tuple(packets))


def open_bundle(scope: Scope, bundle: Bundle, key: bytes) -> tuple[Chunk, ...]:
    """Return nothing unless *all* authenticated manifest and chunk checks pass."""
    context, aes = _scope(scope), _key(key)
    _need(type(bundle) is Bundle and type(bundle.chunks) is tuple
          and 0 < len(bundle.chunks) <= MAX_CHUNKS)
    used = set()
    _check_packet(bundle.manifest, MAX_MANIFEST_BYTES, used)
    for p in bundle.chunks:
        _check_packet(p, MAX_CHUNK_BYTES, used)
    try:
        raw = aes.decrypt(bundle.manifest.nonce, bundle.manifest.ciphertext,
                          _aad(context, "manifest"))
        doc = json.loads(raw)
        _need(type(doc) is dict and type(doc.get("chunks")) is list
              and len(doc["chunks"]) == len(bundle.chunks))
        cursor, total, stream = scope.start, 0, hashlib.sha256()
        chunks, rows = [], []
        for seq, (entry, packet) in enumerate(zip(doc["chunks"], bundle.chunks)):
            _need(type(entry) is dict and _uint(entry.get("start"))
                  and _uint(entry.get("end")) and entry["start"] == cursor
                  and cursor < entry["end"] <= scope.end)
            data = aes.decrypt(packet.nonce, packet.ciphertext,
                               _aad(context, "chunk", seq))
            chunk = Chunk(entry["start"], entry["end"], data)
            _check_chunk(chunk, cursor)
            cursor, total = chunk.end, total + len(data)
            _need(total <= MAX_TOTAL_BYTES)
            stream.update(data)
            rows.append(_entry(seq, chunk, packet))
            chunks.append(chunk)
        _need(cursor == scope.end)
        # Byte-exact canonical recomputation rejects duplicate keys, unexpected
        # fields, wrong types (including bool/int), hashes, sizes and order.
        expected = _canonical(_manifest(context, rows, total, stream.hexdigest()))
        _need(raw == expected)
        return tuple(chunks)
    except (InvalidTag, ValueError, TypeError, KeyError, RecursionError):
        raise Refused("synthetic-envelope-refused") from None
