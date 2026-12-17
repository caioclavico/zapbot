#!/usr/bin/env python3
"""Only the new handoff and IAM order; no live disk or credentials."""
from datetime import datetime, timezone
import importlib.util
from pathlib import Path
import unittest

from a6_snapshot_backup import ProductionBackupError
from a6_snapshot_window_producer import seal_completed, submit_for_exact_read, OPERATION
from a6_rollback_replacement import Book

spec=importlib.util.spec_from_file_location("prior_fixture",Path(__file__).with_name("test-a6-snapshot-window-producer.py"))
fixture=importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)


class Order(unittest.TestCase):
    def setUp(self):
        self.f=fixture.SnapshotProducerTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.f.open()
        self.reads=0
        self.granted=False
        c=self.f.cloud
        original=c.snapshot
        def exact_get(name):
            self.reads+=1
            if not self.granted:
                raise ProductionBackupError("snapshot_provider_permission_denied")
            return original(name)
        c.snapshot=exact_get
    def submit(self):
        return submit_for_exact_read(self.f.path,provider=self.f.cloud,source_disk=fixture.SRC["name"],
                                     cold_state=self.f.cold,stable=lambda:True)
    def seal(self):
        return seal_completed(self.f.path,provider=self.f.cloud,source_disk=fixture.SRC["name"],
                              cold_state=self.f.cold,stable=lambda:True,require_exact_read_window=True)
    def test_create_before_get_then_seal_after_exact_binding(self):
        a=self.submit()
        self.assertEqual(self.reads,0)
        self.assertEqual((a["operationId"],a["snapshotId"],a["sourceDiskId"]),("112233","222233","123456"))
        self.assertEqual((a["intervalSeconds"],a["limitSeconds"]),(5,720))
        self.assertIsNone(Book(self.f.path).read(OPERATION))
        with self.assertRaisesRegex(ProductionBackupError,"permission_denied"):
            self.seal()
        self.assertIsNone(Book(self.f.path).read(OPERATION))
        self.granted=True
        out=self.seal()
        self.assertTrue(out["snapshotOperationSealed"])
        self.assertEqual(self.f.cloud.creates,1)
    def test_seal_cannot_create_or_extend_deadline(self):
        with self.assertRaisesRegex(ProductionBackupError,"exact_read_deadline"):
            self.seal()
        self.assertEqual(self.f.cloud.creates,0)
    def test_running_ack_stays_same_and_does_not_seal(self):
        a=self.submit()
        self.granted=True
        self.f.cloud.result="RUNNING"
        with self.assertRaisesRegex(ProductionBackupError,"operation_pending"):
            self.seal()
        self.assertEqual(self.reads,0)
        self.assertEqual(self.submit(),a)
        self.assertEqual(self.f.cloud.creates,1)
        self.assertIsNone(Book(self.f.path).read(OPERATION))


if __name__=="__main__":
    unittest.main(verbosity=2)
