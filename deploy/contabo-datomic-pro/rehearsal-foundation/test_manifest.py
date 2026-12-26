import dataclasses
import json
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

import manifest as m


class EnvelopeTests(unittest.TestCase):
    def setUp(self):
        self.key = AESGCM.generate_key(bit_length=256)
        self.scope = m.Scope("synthetic-export", "synthetic-source", 8, 14)
        self.chunks = (m.Chunk(8, 11, b"synthetic\0first"),
                       m.Chunk(11, 14, b"synthetic\xffsecond"))
        self.bundle = m.seal(self.scope, self.chunks, self.key)

    def refuse(self, bundle, scope=None, key=None):
        with self.assertRaisesRegex(m.Refused, "^synthetic-envelope-refused$"):
            m.open_bundle(scope or self.scope, bundle, key or self.key)

    def remanifest(self, edit):
        aes = AESGCM(self.key)
        aad = m._aad(m._scope(self.scope), "manifest")
        p = self.bundle.manifest
        doc = json.loads(aes.decrypt(p.nonce, p.ciphertext, aad))
        raw = edit(doc)
        if raw is None:
            raw = m._canonical(doc)
        import os
        nonce = os.urandom(12)
        return dataclasses.replace(self.bundle, manifest=m.Packet(
            nonce, aes.encrypt(nonce, raw, aad)))

    def test_roundtrip_and_nonces(self):
        self.assertEqual(self.chunks, m.open_bundle(self.scope, self.bundle, self.key))
        packets = (*self.bundle.chunks, self.bundle.manifest)
        self.assertEqual(len({p.nonce for p in packets}), len(packets))
        self.assertTrue(all(len(p.nonce) == 12 for p in packets))
        self.assertNotIn(self.chunks[0].data, b"".join(p.ciphertext for p in packets))

    def test_scope_wrong_key(self):
        for scope in (dataclasses.replace(self.scope, source_id="other"),
                      dataclasses.replace(self.scope, export_id="other"),
                      dataclasses.replace(self.scope, start=9),
                      dataclasses.replace(self.scope, end=15)):
            self.refuse(self.bundle, scope=scope)
        self.refuse(self.bundle, key=AESGCM.generate_key(bit_length=256))

    def test_reordered_missing_duplicate_extra(self):
        a, b = self.bundle.chunks
        for chunks in ((b, a), (a,), (a, a), (a, b, a), ()):
            self.refuse(dataclasses.replace(self.bundle, chunks=chunks))

    def test_modified_ciphertext_and_nonce(self):
        for field in ("manifest", "chunk"):
            p = self.bundle.manifest if field == "manifest" else self.bundle.chunks[0]
            for changed in (dataclasses.replace(p, ciphertext=p.ciphertext[:-1] +
                                                bytes([p.ciphertext[-1] ^ 1])),
                            dataclasses.replace(p, nonce=b"\0" * 12)):
                bundle = (dataclasses.replace(self.bundle, manifest=changed)
                          if field == "manifest" else dataclasses.replace(
                              self.bundle, chunks=(changed, self.bundle.chunks[1])))
                self.refuse(bundle)

    def test_manifest_authenticated_but_inconsistent(self):
        edits = (
            lambda d: d["chunks"][0].update(seq=1),
            lambda d: d["chunks"][0].update(seq=False),
            lambda d: d["chunks"][1].update(start=12),
            lambda d: d["chunks"][0].update(bytes=99),
            lambda d: d["chunks"][0].update(sha256="0"*64),
            lambda d: d["chunks"][0].update(cipherSha256="0"*64),
            lambda d: d["chunks"][0].update(nonce="0"*24),
            lambda d: d.update(totalBytes=1),
            lambda d: d.update(streamSha256="0"*64),
            lambda d: d.update(extra=True),
            lambda d: d["chunks"][0].update(extra=True),
            lambda d: d["scope"].update(source="other"),
            lambda d: b'{"chunks":[],"chunks":' + m._canonical(d["chunks"]) + b'}',
            lambda d: json.dumps(d, indent=1).encode(),
        )
        for edit in edits:
            with self.subTest(edit=edit):
                self.refuse(self.remanifest(edit))

    def test_continuity_and_limits_at_seal(self):
        for chunks in ((m.Chunk(9, 11, b"x"), self.chunks[1]),
                       (self.chunks[0], m.Chunk(12, 14, b"x")),
                       (self.chunks[0], m.Chunk(10, 14, b"x")),
                       (self.chunks[0], m.Chunk(11, 15, b"x")),
                       (self.chunks[0], m.Chunk(11, 14, b"")),
                       (self.chunks[0], m.Chunk(11, 14, b"x"*(m.MAX_CHUNK_BYTES+1))),
                       (self.chunks[0],), ()):
            with self.subTest(length=len(chunks)):
                with self.assertRaises(m.Refused):
                    m.seal(self.scope, chunks, self.key)
        with patch.object(m, "MAX_TOTAL_BYTES", 10):
            with self.assertRaises(m.Refused):
                m.seal(self.scope, self.chunks, self.key)
            self.refuse(self.bundle)
        with patch.object(m, "MAX_CHUNKS", 1):
            with self.assertRaises(m.Refused):
                m.seal(self.scope, self.chunks, self.key)
            self.refuse(self.bundle)

    def test_nonce_collision_and_cross_package(self):
        with patch.object(m.os, "urandom", return_value=b"\1"*12):
            with self.assertRaises(m.Refused):
                m.seal(self.scope, self.chunks, self.key)
        # Even a ciphertext from another envelope under the *same* key and scope
        # cannot replace a chunk: the authenticated manifest binds its exact bytes.
        other = m.seal(self.scope, self.chunks, self.key)
        self.refuse(dataclasses.replace(self.bundle, chunks=other.chunks))
        self.refuse(dataclasses.replace(self.bundle, manifest=other.manifest))


if __name__ == "__main__":
    unittest.main()
