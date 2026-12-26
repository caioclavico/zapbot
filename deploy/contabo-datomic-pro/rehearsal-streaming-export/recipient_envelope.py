"""Synthetic-only recipient-bound key envelope for encrypted spool v2.

Caller independently pins full immutable scope, complete checkpoint, recipient
and sender public-key fingerprints. Fresh X25519 ephemeral and random salt
derive an AES256-GCM wrapping key; Ed25519 signs the exact canonical envelope.
This authenticates supplied commitments, not source/target physical identity,
key ownership, manifest semantics or export/migration/release authorization.
No persistence, network, CLI, key delivery or operational replay ledger.
"""
from __future__ import annotations

import hashlib
import json
import os
import re

import spool
from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ed25519, x25519
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

FORMAT = "odisseu-spool-recipient-envelope-v1"
PURPOSE = "synthetic-spool-v2-recipient-key"
SIGN_DOMAIN = b"odisseu-spool-recipient-envelope-sign-v1\0"
WRAP_DOMAIN = b"odisseu-spool-recipient-envelope-aad-v1\0"
KDF_DOMAIN = b"odisseu-spool-recipient-envelope-kdf-v1\0"
MAX_ENVELOPE = 32768
HEX = re.compile(r"[a-f0-9]{64}\Z")
CHECKPOINT_KEYS = {"scope_sha256", "chunks", "last_t", "packet_sha256", "log_sha256",
                   "framed_bytes", "transaction_count", "reservation_count",
                   "reservation_sha256", "complete", "manifest_sha256"}
HEADER_KEYS = {"format", "purpose", "scope", "checkpoint", "recipient_sha256", "sender_sha256",
               "ephemeral_public", "salt", "nonce"}


class Refused(ValueError):
    """Finite refusal without key or private material."""


def need(ok):
    if not ok:
        raise Refused("recipient-envelope-refused")


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, allow_nan=False).encode("ascii")


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def hex_sha(v):
    return type(v) is str and HEX.fullmatch(v) is not None


def uint(v):
    return type(v) is int and 0 <= v < 2**63


def fixed_hex(v, n):
    need(type(v) is str and len(v) == 2*n and re.fullmatch(r"[a-f0-9]+", v) is not None)
    return bytes.fromhex(v)


def public_raw(public_key):
    return public_key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def fingerprint(raw_public):
    need(type(raw_public) is bytes and len(raw_public) == 32)
    return sha(raw_public)


def new_spool_key():
    """Fresh key before a new synthetic spool; never persisted by this module."""
    return AESGCM.generate_key(bit_length=256)


def _context(scope, checkpoint, recipient_sha256, sender_sha256):
    sc = spool.validate_scope(scope)
    need(hex_sha(recipient_sha256) and hex_sha(sender_sha256)
         and sc["recipient_key_id_sha256"] == recipient_sha256)
    need(type(checkpoint) is dict and set(checkpoint) == CHECKPOINT_KEYS)
    cp = dict(checkpoint)
    need(cp["complete"] is True and cp["scope_sha256"] == sha(spool.canonical(sc))
         and all(hex_sha(cp[k]) for k in ("scope_sha256", "packet_sha256", "log_sha256",
                                          "reservation_sha256", "manifest_sha256"))
         and all(uint(cp[k]) for k in ("chunks", "last_t", "framed_bytes",
                                       "transaction_count", "reservation_count"))
         and cp["last_t"] == sc["basis_t"]
         and 1 <= cp["chunks"] <= spool.MAX_CHUNKS
         and cp["chunks"] <= cp["transaction_count"] <= sc["basis_t"]-sc["first_t"]+1
         and 9*cp["transaction_count"] <= cp["framed_bytes"] <= spool.MAX_TOTAL
         and cp["chunks"]+2 <= cp["reservation_count"] <= spool.MAX_NONCES)
    return {"format": FORMAT, "purpose": PURPOSE, "scope": sc, "checkpoint": cp,
            "recipient_sha256": recipient_sha256, "sender_sha256": sender_sha256}


def _derive(shared, salt, header):
    need(type(shared) is bytes and len(shared)==32 and type(salt) is bytes and len(salt)==32)
    info = KDF_DOMAIN + hashlib.sha256(canonical(header)).digest()
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=info).derive(shared)


def seal(scope, complete_checkpoint, key, recipient_public_raw32, sender_ed25519_private,
         *, recipient_sha256, sender_sha256):
    """Wrap the existing fresh per-export spool key for one independently pinned recipient."""
    try:
        context = _context(scope, complete_checkpoint, recipient_sha256, sender_sha256)
        need(type(key) is bytes and len(key)==32
             and isinstance(sender_ed25519_private, ed25519.Ed25519PrivateKey)
             and fingerprint(recipient_public_raw32)==recipient_sha256
             and fingerprint(public_raw(sender_ed25519_private.public_key()))==sender_sha256)
        recipient = x25519.X25519PublicKey.from_public_bytes(recipient_public_raw32)
        ephemeral = x25519.X25519PrivateKey.generate()
        salt = os.urandom(32)
        nonce = os.urandom(12)
        header = {**context, "ephemeral_public":public_raw(ephemeral.public_key()).hex(),
                  "salt":salt.hex(), "nonce":nonce.hex()}
        wrap_key = _derive(ephemeral.exchange(recipient), salt, header)
        encrypted = AESGCM(wrap_key).encrypt(nonce,key,WRAP_DOMAIN+canonical(header))
        payload = {**header, "wrapped_key":encrypted.hex()}
        sig = sender_ed25519_private.sign(SIGN_DOMAIN+canonical(payload))
        raw = canonical({**payload, "signature":sig.hex()})
        need(len(raw)<=MAX_ENVELOPE)
        return raw
    except (ValueError, TypeError, KeyError, InvalidTag, InvalidSignature, UnicodeError, RecursionError):
        raise Refused("recipient-envelope-refused") from None


def _parse(raw):
    need(type(raw) is bytes and 0<len(raw)<=MAX_ENVELOPE)
    def unique(pairs):
        out={}
        for k,v in pairs:
            need(k not in out)
            out[k]=v
        return out
    object_ = json.loads(raw,object_pairs_hook=unique)
    need(type(object_) is dict and set(object_)==HEADER_KEYS|{"wrapped_key","signature"}
         and canonical(object_)==raw)
    return object_


def open_envelope(raw, expected_scope, expected_checkpoint, recipient_x25519_private,
                  sender_public_raw32, *, recipient_sha256, sender_sha256):
    """Verify external bindings and signature before decrypting. Read-only
    repeated verification is allowed; this is not an operational replay gate."""
    try:
        expected = _context(expected_scope, expected_checkpoint, recipient_sha256, sender_sha256)
        need(isinstance(recipient_x25519_private,x25519.X25519PrivateKey)
             and fingerprint(public_raw(recipient_x25519_private.public_key()))==recipient_sha256
             and fingerprint(sender_public_raw32)==sender_sha256)
        doc = _parse(raw)
        # Canonical comparison preserves bool/int distinctions and exact shape.
        need(canonical({k:doc[k] for k in expected})==canonical(expected))
        ephemeral_public = fixed_hex(doc["ephemeral_public"],32)
        salt = fixed_hex(doc["salt"],32)
        nonce = fixed_hex(doc["nonce"],12)
        encrypted = fixed_hex(doc["wrapped_key"],48)
        signature = fixed_hex(doc["signature"],64)
        payload = {k:v for k,v in doc.items() if k!="signature"}
        sender = ed25519.Ed25519PublicKey.from_public_bytes(sender_public_raw32)
        sender.verify(signature,SIGN_DOMAIN+canonical(payload))
        header = {k:doc[k] for k in HEADER_KEYS}
        ephemeral = x25519.X25519PublicKey.from_public_bytes(ephemeral_public)
        wrap_key = _derive(recipient_x25519_private.exchange(ephemeral),salt,header)
        key = AESGCM(wrap_key).decrypt(nonce,encrypted,WRAP_DOMAIN+canonical(header))
        need(type(key) is bytes and len(key)==32)
        return key
    except (ValueError, TypeError, KeyError, InvalidTag, InvalidSignature, UnicodeError, RecursionError):
        raise Refused("recipient-envelope-refused") from None


def open_once(raw, expected_scope, expected_checkpoint, recipient_x25519_private,
              sender_public_raw32, *, recipient_sha256, sender_sha256, seen):
    """Optional synthetic, single-process/single-thread replay demonstration.
    Same semantic scope+checkpoint/fingerprints is refused even with a new
    valid wrapping. Real one-shot authority needs an external durable,
    synchronized ledger; this set is not that and grants no authority.
    """
    try:
        context = _context(expected_scope,expected_checkpoint,recipient_sha256,sender_sha256)
        semantic = sha(canonical(context))
        need(type(seen) is set and len(seen)<16384 and all(hex_sha(x) for x in seen)
             and semantic not in seen)
        key = open_envelope(raw,expected_scope,expected_checkpoint,recipient_x25519_private,
                            sender_public_raw32,recipient_sha256=recipient_sha256,sender_sha256=sender_sha256)
        seen.add(semantic)
        return key
    except (ValueError, TypeError, KeyError, InvalidTag, InvalidSignature, UnicodeError, RecursionError):
        raise Refused("recipient-envelope-refused") from None


if __name__=="__main__":
    raise SystemExit("CODE_ONLY_NO_EXPORT_AUTHORITY")
