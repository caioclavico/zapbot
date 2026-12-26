import concurrent.futures
import os
import threading
from unittest.mock import patch
import tempfile
import unittest
from pathlib import Path
import physical_claim as p


def fixture(**overrides):
    value = dict(version=1, generation=1, host_id="synthetic-host",
                 host_boot_id="10000000-0000-0000-0000-000000000001",
                 storage_id="synthetic-storage", source_fence_sha256="a"*64,
                 import_proof_sha256="b"*64, topology_sha256="c"*64,
                 instance_id="10000000-0000-0000-0000-000000000002",
                 lease_id="10000000-0000-0000-0000-000000000003",
                 writer_container_id="d"*64, peer_container_id="e"*64,
                 pokemon_db_id="odisseu-pokemon-synthetic", platform_db_id="odisseu-platform-synthetic")
    return dict(value, **overrides)


class ClaimTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name).resolve()
        os.chmod(self.path, 0o700)
    def record(self, **overrides):
        return p._record_first(self.path, os.geteuid(), fixture(**overrides))
    def test_no_reuse_even_exact(self):
        receipt = self.record()
        self.assertEqual(receipt["status"], "CLAIMED_NO_AUTHORITY")
        self.assertEqual(len(receipt["sha256"]), 64)
        with self.assertRaises(p.ClaimRefused): self.record()
        with self.assertRaises(p.ClaimRefused): self.record(generation=2)
    def test_atomic_concurrent_claim(self):
        def run(_):
            try: return self.record()["status"]
            except p.ClaimRefused: return "refused"
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
            self.assertEqual(sorted(ex.map(run, range(4))), ["CLAIMED_NO_AUTHORITY"]+["refused"]*3)
    def test_partial_claim_never_replaced(self):
        f = self.path/p.FILE
        f.write_text("{"); os.chmod(f, 0o600)
        with self.assertRaises(p.ClaimRefused): self.record()
        self.assertEqual(f.read_text(), "{")
    def test_wrong_pins_refused_before_creation(self):
        for args in [dict(generation=2), dict(generation=True), dict(platform_db_id="wrong"),
                     dict(peer_container_id="d"*64), dict(source_fence_sha256="bad")]:
            with self.assertRaises(p.ClaimRefused): self.record(**args)
        self.assertFalse((self.path/p.FILE).exists())
    def test_symlink_and_mode_refused(self):
        f = self.path/p.FILE
        outside = self.path/"unrelated"; outside.write_text("keep")
        f.symlink_to(outside)
        with self.assertRaises(p.ClaimRefused): self.record()
        self.assertEqual(outside.read_text(), "keep")
        f.unlink()
        os.chmod(self.path, 0o755)
        with self.assertRaises(p.ClaimRefused): self.record()


    def test_exact_claim_digest_binding_no_authority(self):
        receipt = self.record()
        pins = p.witness_pins(receipt)
        self.assertEqual(pins["claim-sha256"], receipt["sha256"])
        self.assertEqual(pins["scope"], "contabo")
        self.assertEqual(pins["endpoint"], "odisseu-pro-peer:8998")
        self.assertEqual(pins["source-fence-sha256"], fixture()["source_fence_sha256"])
        self.assertNotIn("valid-until-ns", pins)
        with self.assertRaises(p.ClaimRefused):
            p.witness_pins(dict(receipt, sha256="0"*64))
        with self.assertRaises(p.ClaimRefused):
            p.witness_pins(dict(receipt, claim=fixture(host_id="wrong")))


    def test_reader_waits_until_durable_writer(self):
        real_fsync = os.fsync
        entering = threading.Event()
        release = threading.Event()
        first = True
        def delayed(fd):
            nonlocal first
            if first:
                first = False
                entering.set()
                if not release.wait(5):
                    raise AssertionError("test writer timeout")
            return real_fsync(fd)
        with patch.object(p.os, "fsync", side_effect=delayed):
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
                writer = ex.submit(self.record)
                try:
                    self.assertTrue(entering.wait(2))
                    reader = ex.submit(p._read_claim, self.path, os.geteuid())
                    with self.assertRaises(concurrent.futures.TimeoutError):
                        reader.result(timeout=0.1)
                finally:
                    release.set()
                self.assertEqual(writer.result(timeout=2), reader.result(timeout=2))


    def test_reader_fsync_failure_cannot_return_receipt(self):
        original = self.record()
        with patch.object(p.os, "fsync", side_effect=OSError("injected")):
            with self.assertRaises(p.ClaimRefused):
                p._read_claim(self.path, os.geteuid())
        self.assertEqual(original, p._read_claim(self.path, os.geteuid()))
