"""Synthetic filesystem only: no host, Docker, GCE, production volume or data."""
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import Mock, patch

import a6_repair_physical as r
from a6_production_backup import ProductionBackupError
from a6_rollback_replacement import Book
from a6_snapshot_backup import digest


class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="repair-physical-test-")
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name).resolve()
        self.src = root / "source"
        self.src.mkdir()
        (self.src / "synthetic.datomic").write_bytes(b"synthetic only")
        self.root = root / "private"
        self.root.mkdir(mode=0o700)
        self.dest = self.root / "repair-test-1"
        self.dest.mkdir(mode=0o700)
        self.intent = dict(kind=r.INTENT_KIND, window=self.dest.name,
                           baselineSequence=11, baselineSha256=r.BASELINE,
                           completedWindow=r.COMPLETED, priorWindow=r.PRIOR,
                           liveContainers={"node": "a"*64, "jvm": "b"*64},
                           checkpointSha256="c"*64, generation="d"*64,
                           startedAt="2026-12-24T19:00:00Z", **r.AUTHORITY)
        Book(self.dest, owner=os.geteuid()).seal(r.INTENT, self.intent)
        self.exit = dict(containerId="b"*64, running=False, pid=0, exitCode=143,
                         startedAt="2026-12-24T12:48:47Z",
                         finishedAt="2026-12-24T19:00:01Z", restartCount=0)
        self.journal = SimpleNamespace(data={
            "windowId": self.dest.name, "pending": None, "holdReleased": False,
            "deployComplete": False,
            "events": [{"kind": k} for k in ["repair_attempt_opened",
                                           "repair_node_maintenance_requested",
                                           "repair_node_quiescent"]] +
            [dict(kind="intent", op="repair-proof-jvm-exit"),
             dict(kind="done", op="repair-proof-jvm-exit", service="jvm",
                  voluntaryExit=True, exit=self.exit)]})
        self.quiescence = Mock(side_effect=lambda: (self.journal, self.exit))
        self.stable = Mock(return_value=True)
        # Host observations injected only in tests. No generic source override
        # exists in the production function or CLI.
        self.collection = SimpleNamespace(
            node_phase="quiescent", jvm_phase="quiescent",
            documents=[dict(Name="/odisseu-a6-jvm", Id="b"*64, State={"Running":False}),
                       dict(Name="/odisseu-a6-node", Id="a"*64, State={"Running":True})])
        self.start_patch(patch.multiple(
            r, ROOT_UID=os.geteuid(), REPAIR_ROOT=self.root, DATOMIC_SOURCE=str(self.src),
            _collect=Mock(side_effect=lambda:(self.collection, {"hostname":"synthetic"})),
            _no_open_handles=Mock(), _quiescence_reason=Mock(return_value=None),
            _active_writer=Mock(return_value=None), admit=Mock(return_value={"admitted":True})))

    def start_patch(self, p):
        p.start()
        self.addCleanup(p.stop)

    def execute(self):
        return r.physical_backup(self.dest, stable=self.stable, intent=self.intent,
                                 quiescence=self.quiescence)

    def verify(self):
        return r.verify_physical_receipt(self.dest, self.intent,
                                         digest(self.journal.data), digest(self.exit))

    def test_verified_physical_only(self):
        result = self.execute()
        self.assertEqual(self.verify(), result)
        self.assertEqual(result["files"], 1)
        started=Book(self.dest,owner=os.geteuid()).read(r.STARTED)
        self.assertEqual(started["journal"], self.journal.data)
        self.assertEqual(started["exit"], self.exit)
        self.assertFalse(any(result[k] for k in r.AUTHORITY))
        self.assertNotIn("status", result)
        self.assertEqual((self.dest/"restore-isolated/synthetic.datomic").read_bytes(), b"synthetic only")
        self.assertFalse((self.dest/"backup-attestation.json").exists())
        self.assertFalse((self.dest/"backup-manifest.txt").exists())
        # Reopened live data may subsequently change: verification is entirely
        # in the retained isolated book and makes no claim about live equality.
        (self.src/"synthetic.datomic").write_bytes(b"later unrelated state")
        r._collect.reset_mock()
        self.assertEqual(self.verify(), result)
        r._collect.assert_not_called()
        with self.assertRaises(ProductionBackupError):
            self.execute()

    def test_bad_authorization_and_root_path(self):
        for key, value in (("baselineSequence", 10), ("releaseAuthority", True),
                           ("snapshotAuthority", 0), ("repairAuthority", True),
                           ("baselineSha256", "0"*64), ("priorWindow","other")):
            with self.subTest(key=key):
                old=self.intent[key]
                self.intent[key]=value
                with self.assertRaises(ProductionBackupError):
                    self.execute()
                self.intent[key]=old
        self.assertFalse((self.dest/r.STARTED).exists())
        with patch.object(r, "ROOT_UID", os.geteuid()+1):
            with self.assertRaises(ProductionBackupError):
                self.execute()

    def test_before_claim_fail_closed(self):
        cases = [(self.stable, False), (r._quiescence_reason, "writes_in_flight"),
                 (r._active_writer, "datomic_writable"), (r.admit, {"admitted": False})]
        for mock,value in cases:
            original=mock.return_value
            mock.return_value=value
            with self.assertRaises(ProductionBackupError):
                self.execute()
            mock.return_value=original
        r._no_open_handles.side_effect=ProductionBackupError("source_open_handle")
        with self.assertRaises(ProductionBackupError):
            self.execute()
        self.assertFalse((self.dest/r.STARTED).exists())

    def test_wrong_witness(self):
        self.exit["containerId"] = "e"*64
        with self.assertRaises(ProductionBackupError):
            self.execute()
        self.assertFalse((self.dest/r.STARTED).exists())

    def test_partial_copy_preserves_data_and_no_repeat(self):
        copy = r._copy
        def fail_after_backup(*args):
            copy(*args)
            self.stable.return_value=False
        with patch.object(r, "_copy", side_effect=fail_after_backup):
            with self.assertRaises(ProductionBackupError):
                self.execute()
        self.assertTrue((self.dest/r.STARTED).is_file())
        self.assertTrue((self.dest/"data/synthetic.datomic").is_file())
        self.assertFalse((self.dest/r.RESULT).exists())
        self.stable.return_value=True
        with self.assertRaises(ProductionBackupError):
            self.execute()

    def test_partial_restore_preserved(self):
        copy=r._copy
        def fail_restore(source,destination,files):
            if destination.name=="restore-isolated":
                destination.mkdir()
                (destination/"partial").write_bytes(b"partial")
                raise ProductionBackupError("synthetic_restore_failure")
            copy(source,destination,files)
        with patch.object(r, "_copy", side_effect=fail_restore):
            with self.assertRaises(ProductionBackupError):
                self.execute()
        self.assertTrue((self.dest/"restore-isolated/partial").exists())
        self.assertTrue((self.dest/"data/synthetic.datomic").exists())
        self.assertFalse((self.dest/r.RESULT).exists())
        with self.assertRaises(ProductionBackupError):
            self.execute()

    def test_restore_tamper_and_bad_hash(self):
        self.execute()
        with self.assertRaises(ProductionBackupError):
            r.verify_physical_receipt(self.dest, self.intent, "d"*64, digest(self.exit))
        (self.dest/"restore-isolated/synthetic.datomic").write_bytes(b"changed")
        with self.assertRaises(ProductionBackupError):
            self.verify()

    def test_started_witness_tamper(self):
        self.execute()
        book=Book(self.dest, owner=os.geteuid())
        original=book.read(r.STARTED)
        path=self.dest/r.STARTED
        path.unlink()
        book.seal(r.STARTED, {**original,"journal": {**original["journal"],"updatedAt":"tampered"}})
        with self.assertRaises(ProductionBackupError):
            self.verify()

    def test_symlink_and_hardlink_refused(self):
        link=self.src/"malicious"
        link.symlink_to(self.src/"synthetic.datomic")
        with self.assertRaises(ProductionBackupError):
            self.execute()
        link.unlink()
        os.link(self.src/"synthetic.datomic", link)
        with self.assertRaises(ProductionBackupError):
            self.execute()
        self.assertFalse((self.dest/r.STARTED).exists())

if __name__ == "__main__":
    unittest.main()
