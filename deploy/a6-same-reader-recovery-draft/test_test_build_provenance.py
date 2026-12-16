"""Fixture tests of the OCI graph; not a host or provenance attestation."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import environment_acceptance as a
import test_build_provenance as p


class TestOCIGraph(unittest.TestCase):
    def test_observed_config_and_tampering(self):
        with tempfile.TemporaryDirectory() as td:
            layout = Path(td)
            b = layout / "blobs" / "sha256"
            b.mkdir(parents=True)
            def blob(media, raw):
                h = a.sha(raw)
                (b / h).write_bytes(raw)
                return {"mediaType": media, "digest": "sha256:" + h, "size": len(raw)}
            def read(path, size, retain, limit):
                raw = path.read_bytes()
                self.assertLessEqual(len(raw), limit)
                if size is not None:
                    self.assertEqual(size, len(raw))
                return raw if retain else b"", a.sha(raw)
            c = blob(p.CONFIG, a.enc({"os":"linux","architecture":"amd64"}))
            l = blob(sorted(p.LAYERS)[0], b"test bytes")
            m = blob(p.MANIFEST, a.enc({"schemaVersion":2, "config":c, "layers":[l]}))
            (layout / "index.json").write_bytes(a.enc({"schemaVersion":2, "manifests":[m]}))
            (layout / "oci-layout").write_bytes(a.enc({"imageLayoutVersion":"1.0.0"}))
            with patch.object(p.os, "geteuid", return_value=0), patch.object(p.a, "private_dir", Path.stat), patch.object(p, "_hash_file", read):
                self.assertEqual(p.measure(layout, c["digest"][7:])["manifestDigest"], m["digest"])
                with self.assertRaisesRegex(ValueError, "observed-config-divergent"):
                    p.measure(layout, "f" * 64)
                path = b / l["digest"][7:]
                path.write_bytes(b"fake bytes")
                with self.assertRaisesRegex(ValueError, "content-mismatch"):
                    p.measure(layout, c["digest"][7:])
                path.write_bytes(b"test bytes")
                extra = b / ("0" * 64)
                extra.write_bytes(b"extra")
                with self.assertRaisesRegex(ValueError, "blob-set-divergent"):
                    p.measure(layout, c["digest"][7:])
