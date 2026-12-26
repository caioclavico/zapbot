"""Synthetic-only source-side resume key escrow for encrypted spool v2.

The caller independently provisions and protects a distinct 32-byte KEK,
and pins its non-secret identifier, protected executor identity and exact
immutable spool scope. This module only wraps/recovers the existing spool key;
it does not persist either key, provision a KEK, authenticate host identity,
verify a spool checkpoint, or grant export/migration/release authority.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re

import spool
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCMSIV
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

FORMAT="odisseu-spool-source-resume-escrow-v1"
PURPOSE="synthetic-source-spool-resume-key"
KDF_DOMAIN=b"odisseu-source-resume-escrow-hkdf-v1\0"
AAD_DOMAIN=b"odisseu-source-resume-escrow-aad-v1\0"
MAX_ESCROW=16384
HEX=re.compile(r"[0-9a-f]{64}\Z")
HEADER={"format","purpose","scope","kek_id_sha256","protected_identity_sha256","salt","nonce"}


class Refused(ValueError):
    """Finite refusal; never includes key or source contents."""


def need(ok):
    if not ok:
        raise Refused("resume-key-escrow-refused")


def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=True,allow_nan=False).encode("ascii")


def _hash(v):
    return type(v) is str and HEX.fullmatch(v) is not None


def _hex(v,n):
    need(type(v) is str and len(v)==2*n and re.fullmatch(r"[0-9a-f]+",v) is not None)
    return bytes.fromhex(v)


def _context(scope,kek_id_sha256,protected_identity_sha256):
    sc=spool.validate_scope(scope)
    need(_hash(kek_id_sha256) and _hash(protected_identity_sha256))
    return {"format":FORMAT,"purpose":PURPOSE,"scope":sc,
            "kek_id_sha256":kek_id_sha256,"protected_identity_sha256":protected_identity_sha256}


def _derive(kek,salt,header):
    need(type(kek) is bytes and len(kek)==32 and type(salt) is bytes and len(salt)==32)
    info=KDF_DOMAIN+hashlib.sha256(canonical(header)).digest()
    return HKDF(algorithm=hashes.SHA256(),length=32,salt=salt,info=info).derive(kek)


def seal(scope,key,kek,*,kek_id_sha256,protected_identity_sha256):
    """Wrap an existing fresh per-export spool key before writing any spool
    chunks. Caller must durably retain this ciphertext and protect the KEK
    separately from it; no actual storage/key service is implemented here.
    """
    try:
        context=_context(scope,kek_id_sha256,protected_identity_sha256)
        need(type(key) is bytes and len(key)==32 and type(kek) is bytes and len(kek)==32
             and not hmac.compare_digest(key,kek))
        salt=os.urandom(32);nonce=os.urandom(12)
        header={**context,"salt":salt.hex(),"nonce":nonce.hex()}
        wrapping_key=_derive(kek,salt,header)
        encrypted=AESGCMSIV(wrapping_key).encrypt(nonce,key,AAD_DOMAIN+canonical(header))
        raw=canonical({**header,"wrapped_key":encrypted.hex()})
        need(len(raw)<=MAX_ESCROW)
        return raw
    except (ValueError,TypeError,KeyError,InvalidTag,UnicodeError,RecursionError):
        raise Refused("resume-key-escrow-refused") from None


def _parse(raw):
    need(type(raw) is bytes and 0<len(raw)<=MAX_ESCROW)
    def unique(pairs):
        out={}
        for k,v in pairs:
            need(k not in out);out[k]=v
        return out
    value=json.loads(raw,object_pairs_hook=unique)
    need(type(value) is dict and set(value)==HEADER|{"wrapped_key"} and canonical(value)==raw)
    return value


def recover(raw,expected_scope,kek,*,kek_id_sha256,protected_identity_sha256):
    """Return the exact spool key after authenticated, independently pinned
    source identity/scope/KEK ID checks. Caller must then verify its externally
    retained spool checkpoint and ciphertext chain before resuming; a valid
    escrow does not itself authorize a resume or establish checkpoint freshness.
    Repeated recovery is intentional for crash recovery, not a replay grant.
    """
    try:
        expected=_context(expected_scope,kek_id_sha256,protected_identity_sha256)
        need(type(kek) is bytes and len(kek)==32)
        doc=_parse(raw)
        need(canonical({k:doc[k] for k in expected})==canonical(expected))
        salt=_hex(doc["salt"],32);nonce=_hex(doc["nonce"],12);encrypted=_hex(doc["wrapped_key"],48)
        header={k:doc[k] for k in HEADER}
        wrapping_key=_derive(kek,salt,header)
        key=AESGCMSIV(wrapping_key).decrypt(nonce,encrypted,AAD_DOMAIN+canonical(header))
        need(type(key) is bytes and len(key)==32 and not hmac.compare_digest(key,kek))
        return key
    except (ValueError,TypeError,KeyError,InvalidTag,UnicodeError,RecursionError):
        raise Refused("resume-key-escrow-refused") from None


if __name__=="__main__":
    raise SystemExit("CODE_ONLY_NO_EXPORT_AUTHORITY")
