#!/usr/bin/env python3
"""Proof domains for completed-recovery maintenance snapshots; synthetic root book."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import a6_fresh_snapshot_emission as fresh
import a6_snapshot_archive_link as archive
import a6_snapshot_window_producer as producer
from a6_snapshot_backup import ProductionBackupError, digest

WINDOW = "gha-51191546990"
PROOF = "a" * 64
NONCE = "b" * 64
SOURCE = "c" * 64
VOLUME = "datomic-fixture"


class FakeBook:
    """Only filesystem test double; production Book's root checks stay intact."""
    def __init__(self, path):
        self.path = Path(path)
        self.path.mkdir(exist_ok=True, parents=True)

    def read(self, name):
        p = self.path / name
        return json.loads(p.read_text()) if p.exists() else None

    def seal(self, name, value):
        p = self.path / name
        if p.exists() and self.read(name) != value:
            raise ProductionBackupError("fixture_book_conflict")
        p.write_text(json.dumps(value))


class SnapshotOriginTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.destination = self.root / "cold-fixture"
        self.destination.mkdir()
        for target, name, fake in ((archive, "Book", FakeBook), (fresh, "Book", FakeBook),
                                   (fresh, "source_fingerprint", lambda _: SOURCE),
                                   (archive, "source_fingerprint", lambda _: SOURCE)):
            p = patch.object(target, name, fake)
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(fresh.os, "geteuid", return_value=0)
        p.start()
        self.addCleanup(p.stop)
        self.record = {"window": self.destination.name, "volume": VOLUME,
                       "snapshot": {"name": "snapshot-fixture", "creationTimestamp": "2026-12-23T11:00:00Z"},
                       "previousSha256": SOURCE, "restoreDiskId": "777"}
        p = patch.object(archive, "_load", side_effect=lambda *_: (self.record, PROOF))
        p.start()
        self.addCleanup(p.stop)
        for module in (fresh, archive):
            p = patch.object(module, "require_retained", return_value={"proofSha256": PROOF})
            p.start()
            self.addCleanup(p.stop)

    def sealed(self, **origin):
        b = FakeBook(self.destination)
        attempt = {"nonce": NONCE, "window": self.destination.name, "original": SOURCE,
                   "startedAt": "2026-12-23T10:00:00Z", "snapshot": self.record["snapshot"]["name"],
                   **archive.origin_fields(**origin)}
        seal = {"attempt": digest(attempt), "snapshot": digest(self.record["snapshot"]), "proof": PROOF}
        b.seal(fresh.ATTEMPT, attempt)
        b.seal(fresh.SEALED, seal)
        b.seal(archive.LINK, archive._link(self.record, PROOF, **origin))
        return attempt, seal

    def selected(self, **origin):
        fresh.select_issued(self.destination, VOLUME, nonce=NONCE, proof=PROOF,
                            stable=lambda: True, **origin)

    def test_origin_exclusive_and_old_wire_unchanged(self):
        self.assertEqual(archive.origin_fields(failed_window=WINDOW), {"failedWindow": WINDOW})
        self.assertEqual(archive.origin_fields(completed_window=WINDOW), {"completedRecoveryWindow": WINDOW})
        for bad in ({}, {"failed_window": WINDOW, "completed_window": WINDOW},
                    {"completed_window": "../gha-7"}, {"completed_window": 22}):
            with self.subTest(bad=bad), self.assertRaises(ProductionBackupError):
                archive.origin_fields(**bad)
        for bad in ({}, {"failedWindow": WINDOW, "completedRecoveryWindow": None},
                    {"failedWindow": None, "completedRecoveryWindow": WINDOW},
                    {"completedRecoveryWindow": None}):
            with self.subTest(bad=bad), self.assertRaises(ProductionBackupError):
                archive.read_origin(bad)
        wire = archive._link(self.record, PROOF, WINDOW)
        self.assertEqual(wire, {"protocol": archive.KIND, "failedWindow": WINDOW,
                               "window": self.destination.name, "volume": VOLUME,
                               "proofSha256": PROOF, "snapshotIdentitySha256": digest(self.record["snapshot"]),
                               "previousSha256": SOURCE, "restoredDiskId": "777"})
        self.assertEqual(fresh._selection_name(WINDOW), "snapshot-selected-" + WINDOW + ".json")

    def test_begin_records_distinct_authority(self):
        with patch.object(fresh.secrets, "token_hex", return_value=NONCE):
            result = fresh.begin(self.destination, project="project", zone="zone", snapshot_name="snapshot-fixture",
                                 completed_window=WINDOW, original={}, stable=lambda: True)
        a = FakeBook(self.destination).read(fresh.ATTEMPT)
        self.assertEqual(result, NONCE)
        self.assertEqual(a["completedRecoveryWindow"], WINDOW)
        self.assertNotIn("failedWindow", a)
        self.assertEqual(fresh._selection_name(completed_window=WINDOW),
                         "snapshot-completed-recovery-selected-" + WINDOW + ".json")
        with self.assertRaises(ProductionBackupError):
            fresh.begin(self.destination, project="project", zone="zone", snapshot_name="snapshot-fixture",
                        failed_window=WINDOW, completed_window=WINDOW, original={}, stable=lambda: True)

    def test_open_attempt_refuses_bad_origin_before_mkdir(self):
        gone = self.root / "not-created"
        with self.assertRaises(ProductionBackupError):
            producer.open_attempt(gone, provider=None, source_disk="source", original={},
                                  failed_window=WINDOW, completed_window=WINDOW, stable=lambda: True)
        self.assertFalse(gone.exists())

    def test_completed_proof_cannot_be_consumed_as_failed(self):
        self.sealed(completed_window=WINDOW)
        self.selected(completed_window=WINDOW)
        provider = type("Provider", (), {"snapshot": lambda *_: {}})()
        self.assertEqual(fresh.FreshArchiveBinding(self.destination, VOLUME, provider=provider,
                                                  completed_window=WINDOW).proof({}), PROOF)
        for assert_bad in (
            lambda: archive.ArchiveBinding(self.destination, VOLUME, WINDOW, provider).proof({}),
            lambda: fresh.FreshArchiveBinding(self.destination, VOLUME, WINDOW, provider).proof({}),
            lambda: fresh.select_issued(self.destination, VOLUME, WINDOW, NONCE, PROOF, lambda: True),
            lambda: fresh.fresh_status(self.destination, VOLUME, provider, failed_window=WINDOW),
            lambda: fresh.require_committed_selection(self.root, VOLUME, PROOF, failed_window=WINDOW),
        ):
            with self.assertRaises(ProductionBackupError):
                assert_bad()
        self.assertTrue(fresh.fresh_status(self.destination, VOLUME, provider, completed_window=WINDOW)["archiveLinked"])
        fresh.require_committed_selection(self.root, VOLUME, PROOF)
        fresh.require_committed_selection(self.root, VOLUME, PROOF, completed_window=WINDOW)
        self.assertFalse((self.root / fresh._selection_name(WINDOW)).exists())

    def test_failed_proof_cannot_be_consumed_as_completed(self):
        self.sealed(failed_window=WINDOW)
        self.selected(failed_window=WINDOW)
        provider = type("Provider", (), {"snapshot": lambda *_: {}})()
        self.assertEqual(fresh.FreshArchiveBinding(self.destination, VOLUME, WINDOW, provider).proof({}), PROOF)
        with self.assertRaises(ProductionBackupError):
            fresh.FreshArchiveBinding(self.destination, VOLUME, provider=provider, completed_window=WINDOW).proof({})
        with self.assertRaises(ProductionBackupError):
            fresh.require_committed_selection(self.root, VOLUME, PROOF, completed_window=WINDOW)
        fresh.require_committed_selection(self.root, VOLUME, PROOF, failed_window=WINDOW)

    def test_copied_selector_under_other_domain_is_refused(self):
        self.sealed(completed_window=WINDOW)
        self.selected(completed_window=WINDOW)
        root = FakeBook(self.root)
        root.seal(fresh._selection_name(WINDOW), root.read(fresh._selection_name(completed_window=WINDOW)))
        with self.assertRaises(ProductionBackupError):
            fresh.require_committed_selection(self.root, VOLUME, PROOF)

    def test_archive_issue_records_completed_type_and_validates_legacy_type(self):
        class Provider:
            project = "project"
            zone = "zone"
            def disk(self, name, zone=None):
                return {"name": name, "selfLink": archive.GCE +
                        f"projects/{self.project}/zones/{zone or self.zone}/disks/{name}"}
            def snapshot(self, name):
                return {"name": name}
        provider = Provider()
        with patch.object(archive, "issue", return_value={"proofSha256": PROOF}) as mock_issue, \
                patch.object(archive, "status", return_value={"ok": True}):
            result = archive.issue_linked(self.destination, completed_window=WINDOW, provider=provider,
                                          source_disk_name="source", snapshot_name="snapshot-fixture",
                                          restored_disk_name="restored", restored_disk_zone="zone",
                                          volume=VOLUME)
        self.assertTrue(result["archiveLinked"])
        mock_issue.assert_called_once()
        link = FakeBook(self.destination).read(archive.LINK)
        self.assertEqual(link["completedRecoveryWindow"], WINDOW)
        self.assertNotIn("failedWindow", link)
        self.assertEqual(archive._bound(self.destination, VOLUME, completed_window=WINDOW)[1], PROOF)
        with self.assertRaises(ProductionBackupError):
            archive._bound(self.destination, VOLUME, failed_window=WINDOW)

    def test_emit_forwards_only_typed_authority_to_issuer_and_seal(self):
        class Provider:
            project = "project"
            zone = "zone"
            def global_operation(self, name):
                return {"name": name}
        a = {"nonce": NONCE, "startedAt": "2026-12-23T10:00:00Z", "window": self.destination.name,
             "project": "project", "zone": "zone", "snapshot": "snapshot-fixture",
             "original": SOURCE, "completedRecoveryWindow": WINDOW}
        FakeBook(self.destination).seal(fresh.ATTEMPT, a)
        self.record["snapshot"]["id"] = "111"
        def fake_issue(destination, **kw):
            self.assertEqual(archive.origin_fields(completed_window=kw["completed_window"]),
                             {"completedRecoveryWindow": WINDOW})
            self.assertNotIn("failed_window", kw)
            FakeBook(destination).seal(archive.LINK, archive._link(self.record, PROOF, completed_window=WINDOW))
            return {"proofSha256": PROOF}
        with patch.object(fresh, "_completed_target", return_value="111"), \
                patch.object(fresh, "issue_linked", side_effect=fake_issue) as called:
            self.assertEqual(fresh.emit(self.destination, nonce=NONCE, provider=Provider(), operation="operation",
                                       source_disk_name="source", restored_disk_name="restored",
                                       restored_disk_zone="zone", stable=lambda: True,
                                       observe=lambda: {"volume": VOLUME, "old_before": SOURCE,
                                                        "old_after": SOURCE, "observed_exit": {
                                                            "finishedAt": "2026-12-23T10:10:00Z"}}),
                             {"proofSha256": PROOF})
        called.assert_called_once()
        fresh._checked_seal(self.destination, VOLUME, completed_window=WINDOW)
        self.selected(completed_window=WINDOW)
        fresh.require_committed_selection(self.root, VOLUME, PROOF, completed_window=WINDOW)

    def test_ambiguous_attempt_or_link_is_rejected(self):
        self.sealed(completed_window=WINDOW)
        for file in (fresh.ATTEMPT, archive.LINK):
            path = self.destination / file
            original = json.loads(path.read_text())
            tampered = copy.deepcopy(original)
            tampered["failedWindow"] = WINDOW
            path.write_text(json.dumps(tampered))
            with self.assertRaises(ProductionBackupError):
                fresh._checked_seal(self.destination, VOLUME, completed_window=WINDOW)
            path.write_text(json.dumps(original))


if __name__ == "__main__":
    unittest.main(verbosity=2)
