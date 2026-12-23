#!/usr/bin/env python3
"""Tests of snapshot provenance, logical proof, and non-fallback semantics."""
from pathlib import Path
from types import SimpleNamespace
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest

import a6_snapshot_backup as s
from a6_production_backup import ProductionBackupError


class SnapshotProof(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dest = Path(temp.name).resolve() / "window"
        self.dest.mkdir(mode=0o700)
        # This suite runs unprivileged in CI. Mode/owner and sudo policy are
        # separately exercised on the root-installed disposable kit.
        for mock in (patch.object(s.os, "geteuid", return_value=0), patch.object(s, "_private")):
            mock.start()
            self.addCleanup(mock.stop)
        project, zone = "a6-test-project", "us-central1-a"
        snapshot_link = s.GCE + f"projects/{project}/global/snapshots/a6-test"
        disk = s.GCE + f"projects/{project}/zones/{zone}/disks/source"
        observed = dict(containerId="a"*64, running=False, pid=0, exitCode=143,
                        restartCount=0, startedAt="2026-12-15T01:00:00Z", finishedAt="2026-12-15T01:01:00Z")
        journal = SimpleNamespace(data={"pending": None, "events": [
            dict(kind="done", service="jvm", voluntaryExit=True, exit=observed)]})
        fixture = {"status":"PASS","logicalSha256":"b"*64}
        self.data = dict(project=project, zone=zone, source=dict(id="1", name="source", selfLink=disk),
                        snapshot=dict(name="a6-test", id="2", status="READY", selfLink=snapshot_link,
                                      sourceDisk=disk, sourceDiskId="1", creationTimestamp="2026-12-15T01:02:00Z"),
                        restored_disk=dict(id="3", status="READY", sourceSnapshot=snapshot_link, sourceSnapshotId="2"),
                        journal=journal, observed_exit=observed, source_manifest={"core/file":"a"*64},
                        restore_manifest={"core/file":"a"*64}, expected_audit=fixture,
                        observed_audit=fixture.copy(), restore_readonly=True, old_before="c"*64,
                        old_after="c"*64, volume="odisseu-a6-cutover-datomic")

    def test_seal_and_verify_retention_live(self):
        status = s.issue(self.dest, **self.data)
        self.assertEqual(s.require_retained(self.dest, self.data["volume"],
                                           lambda name: self.data["snapshot"]), status)
        self.assertNotIn("snapshot", status)
        self.assertNotIn("sourceDiskId", status)
        with self.assertRaisesRegex(ProductionBackupError, "snapshot_retention_unverified"):
            s.require_retained(self.dest, self.data["volume"], lambda name: {})
        with self.assertRaises(FileExistsError):
            s.issue(self.dest, **self.data)

    def test_incomplete_or_divergent_proof_cannot_be_written(self):
        for changes, error in (
            ({"restore_manifest":{}}, "snapshot_restore_manifest_mismatch"),
            ({"restore_readonly":False}, "snapshot_restore_identity_invalid"),
            ({"restored_disk":self.data["restored_disk"]|{"sourceSnapshotId":"4"}}, "snapshot_restore_identity_invalid"),
            ({"observed_audit":{}}, "snapshot_restore_logic_mismatch"),
            ({"observed_audit":self.data["observed_audit"]|{"logicalSha256":"d"*64}}, "snapshot_restore_logic_mismatch"),
            ({"snapshot":self.data["snapshot"]|{"status":"CREATING"}}, "snapshot_identity_mismatch"),
            ({"snapshot":self.data["snapshot"]|{"creationTimestamp":"2026-12-15T01:00:00Z"}}, "snapshot_timing_invalid"),
            ({"journal":SimpleNamespace(data={"events":[]})}, "snapshot_quiescence_unverified"),
            ({"old_after":"d"*64}, "snapshot_previous_changed"),
        ):
            with self.subTest(error=error), self.assertRaisesRegex(ProductionBackupError, error):
                s.issue(self.dest, **(self.data|changes))
            self.assertFalse(self.dest.joinpath("gce-snapshot-attestation.json").exists())
        with self.assertRaisesRegex(ProductionBackupError, "snapshot_receipt_invalid"):
            s.status(self.dest, self.data["volume"])


if __name__ == "__main__":
    unittest.main()
