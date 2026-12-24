#!/usr/bin/env python3
"""Additional-holder cold sidecar cannot be substituted for predecessor evidence."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import a6_fresh_snapshot_emission as fresh
import a6_snapshot_archive_link as archive
import a6_snapshot_backup as backup
from a6_snapshot_backup import ProductionBackupError, digest
from a6_rollback_replacement import source_fingerprint
from a6_retained_rollback import fingerprint

WINDOW = "gha-51191546990"
PROOF = "a" * 64
NONCE = "b" * 64
SOURCE = "c" * 64
VOLUME = "datomic-fixture"
HOLDER = "1" * 64
LIVE_IMAGE = "sha256:" + "2" * 64
NAME = "odisseu-a6-jvm-rollback-125306c26929"


class FakeBook:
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


def holder_doc():
    return {"Id": HOLDER, "Name": "/" + NAME, "Image": LIVE_IMAGE,
            "Created": "2026-12-22T01:00:00Z", "Config": {"Labels": {"org.opencontainers.image.revision": "125306c26929" + "0" * 28}},
            "HostConfig": {"RestartPolicy": {"Name": "no"}, "Privileged": False, "AutoRemove": False,
                           "Mounts": [{"Target": "/data/datomic-local", "Type": "volume", "Source": VOLUME}]},
            "Mounts": [{"Type": "volume", "Name": VOLUME, "Source": "/var/lib/docker/volumes/fixture/_data",
                        "Destination": "/data/datomic-local", "RW": True}], "RestartCount": 0,
            "State": {"Status": "exited", "Running": False, "Paused": False, "Restarting": False,
                      "Dead": False, "Pid": 0, "OOMKilled": False, "ExitCode": 143,
                      "StartedAt": "2026-12-22T01:01:00Z", "FinishedAt": "2026-12-22T01:02:00Z"}}


class AdditionalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.destination = self.root / "cold-fixture"
        self.destination.mkdir()
        self.book = FakeBook(self.destination)
        for module in (fresh, archive):
            self.patch(module, "Book", FakeBook)
        p = patch.object(fresh.os, "geteuid", return_value=0)
        p.start()
        self.addCleanup(p.stop)
        self.holder = holder_doc()
        self.target = {"name": NAME, "id": HOLDER, "image": LIVE_IMAGE,
                       "fingerprint": fingerprint(self.holder, "jvm", VOLUME),
                       "sourceFingerprint": source_fingerprint(self.holder)}
        self.attempt = {"nonce": NONCE, "window": self.destination.name, "original": SOURCE,
                        "startedAt": "2026-12-23T10:00:00Z", "snapshot": "snapshot-fixture",
                        "completedRecoveryWindow": WINDOW}
        self.intent = {"kind": fresh._COMPLETED_KIND, "completedWindow": WINDOW,
                       "attemptSha256": digest(self.attempt), "original": SOURCE,
                       "additional": self.target,
                       "live": {"jvm": {"id": "3" * 64, "image": LIVE_IMAGE}, "node": {"id": "4" * 64}},
                       "previous": {"jvm": {"id": "5" * 64, "image": "sha256:" + "6" * 64}, "node": {"id": "7" * 64}}}
        self.audit = {"status": "PASS", "logicalSha256": "8" * 64}
        self.source = {"attempt": digest(self.attempt), "original": SOURCE, "journal": "9" * 64,
                       "exit": "a" * 64, "sourceManifest": "b" * 64, "audit": self.audit}
        self.cold_state = {"attempt": digest(self.attempt), "journal": self.source["journal"],
                           "exit": self.source["exit"], "finishedAt": "2026-12-23T10:05:00Z",
                           "sourceManifest": self.source["sourceManifest"], "audit": digest(self.audit)}
        self.record = {"window": self.destination.name, "volume": VOLUME,
                       "snapshot": {"name": "snapshot-fixture", "creationTimestamp": "2026-12-23T11:00:00Z"},
                       "previousSha256": SOURCE, "restoreDiskId": "777", "sourcePreserved": True,
                       "restoreIsolated": True, "manifestSha256": self.source["sourceManifest"],
                       "logicalSha256": self.audit["logicalSha256"], "journalSha256": self.source["journal"],
                       "voluntaryExitSha256": self.source["exit"], "files": 1}
        self.patch(backup, "_load", lambda *_: (self.record, PROOF))
        self.patch(archive, "_load", lambda *_: (self.record, PROOF))
        self.book.seal(fresh.ATTEMPT, self.attempt)
        self.book.seal(fresh._COMPLETED_INTENT, self.intent)
        self.book.seal(fresh._COLD_SOURCE, self.source)
        self.provider_calls = []
        class Provider:
            pass
        self.provider = Provider()
        self.provider.snapshot = lambda name: self.provider_calls.append(name) or dict(self.record["snapshot"])

    def patch(self, module, key, value):
        p = patch.object(module, key, value)
        p.start()
        self.addCleanup(p.stop)

    def cold(self, after=None):
        return fresh.seal_completed_additional_holder_cold(self.destination, completed_window=WINDOW,
                                                            volume=VOLUME, holder_before=self.holder,
                                                            holder_after=after or self.holder,
                                                            cold_state=self.cold_state, stable=lambda: True)

    def primary(self):
        seal = {"attempt": digest(self.attempt), "snapshot": digest(self.record["snapshot"]), "proof": PROOF}
        self.book.seal(fresh.SEALED, seal)
        self.book.seal(archive.LINK, archive._link(self.record, PROOF, completed_window=WINDOW))
        fresh.select_issued(self.destination, VOLUME, nonce=NONCE, proof=PROOF, stable=lambda: True,
                            completed_window=WINDOW)

    def finalized(self):
        return fresh.finalize_completed_additional_holder(self.destination, completed_window=WINDOW, volume=VOLUME,
                                                           holder=self.holder, provider=self.provider, stable=lambda: True)

    def binding(self, window=WINDOW):
        return fresh.CompletedAdditionalHolderBinding(self.destination, VOLUME, provider=self.provider,
                                                       completed_window=window)

    def mutate(self, file, edit):
        p = self.destination / file
        value = json.loads(p.read_text())
        edit(value)
        p.write_text(json.dumps(value))

    def test_main_shared_submit_seal_finish_additional_guard_uses_record_not_tuple(self):
        from types import SimpleNamespace
        import a6_snapshot_window_host as host
        self.cold()
        # Actual sealed records and actual verifier, not a fabricated tuple.
        actual=fresh._checked_additional_cold(self.destination,VOLUME,WINDOW)
        self.assertIsInstance(actual,tuple)
        self.assertEqual(actual[1]["holder"],self.target)
        # Red reproduction of the pre-fix dispatch's exact expression.
        with self.assertRaises(TypeError):
            _=actual["holder"]
        guarded=SimpleNamespace(cold_for_snapshot=lambda:self.cold_state)
        with patch.object(host,"DATOMIC_VOLUME",VOLUME):
            for action in ("submit","seal","finish"):
                with self.subTest(action=action):
                    host._check_completed_additional_before_snapshot(action,self.destination,self.intent,guarded,
                                                                      lambda:True,inspect=lambda _:self.holder)
            with self.assertRaises(ProductionBackupError):
                host._check_completed_additional_before_snapshot("submit",self.destination,self.intent,guarded,
                                                                  lambda:False,inspect=lambda _:self.holder)
            guarded.cold_for_snapshot=lambda:{**self.cold_state,"journal":"f"*64}
            with self.assertRaises(ProductionBackupError):
                host._check_completed_additional_before_snapshot("submit",self.destination,self.intent,guarded,
                                                                  lambda:True,inspect=lambda _:self.holder)
            guarded.cold_for_snapshot=lambda:self.cold_state
            with self.assertRaises(ProductionBackupError):
                host._check_completed_additional_before_snapshot("submit",self.destination,self.intent,guarded,
                     lambda:True,inspect=lambda _:{**self.holder,"Id":"f"*64})

    def test_cold_authorizes_only_exact_fingerprint_and_rejects_holding_drift(self):
        for field, bad in (("Id", "f" * 64), ("Image", "sha256:" + "f" * 64), ("Name", "/other")):
            other = copy.deepcopy(self.holder)
            other[field] = bad
            with self.subTest(field=field), self.assertRaises(ProductionBackupError):
                self.cold(after=other)
        other = copy.deepcopy(self.holder)
        other["RestartCount"] = 1
        with self.assertRaises(ProductionBackupError):
            self.cold(after=other)
        self.assertFalse((self.destination / fresh.ADDITIONAL_COLD).exists())
        self.cold()
        self.assertTrue((self.destination / fresh.ADDITIONAL_COLD).exists())
        self.cold()  # idempotent cold seal before primary issuance

    def test_approved_exact_sidecar_and_fresh_distinct_proof_each_lookup(self):
        self.cold()
        self.primary()
        proof = self.finalized()
        self.assertNotEqual(proof, PROOF)
        self.assertEqual(self.finalized(), proof)
        self.assertEqual(self.binding().proof(self.holder), proof)
        self.assertEqual(self.binding().proof(self.holder), proof)
        self.assertEqual(len(self.provider_calls), 4)
        selected = fresh.require_completed_additional_selection(self.root, VOLUME, proof, completed_window=WINDOW,
                                                               holder_id=HOLDER, provider=self.provider)
        self.assertEqual(selected["primaryProofSha256"], PROOF)
        self.assertEqual(selected["holder"], self.target)
        for bad in (lambda: fresh.require_committed_selection(self.root, VOLUME, proof, completed_window=WINDOW),
                    lambda: fresh.require_completed_additional_selection(self.root, VOLUME, PROOF, completed_window=WINDOW),
                    lambda: self.binding("gha-99999").proof(self.holder),
                    lambda: fresh.require_completed_additional_selection(self.root, VOLUME, proof, completed_window=WINDOW,
                                                                            holder_id="e" * 64),
                    lambda: self.binding().park(book=FakeBook(self.root / "rep"), previous_name="another-name")):
            with self.assertRaises(ProductionBackupError):
                bad()
        self.provider.snapshot = lambda _: {"name": "snapshot-fixture", "status": "DELETED"}
        with self.assertRaises(ProductionBackupError):
            self.binding().proof(self.holder)

    def test_missing_cold_or_final_prevents_proof_and_retroactive_sidecar(self):
        self.primary()
        with self.assertRaises(ProductionBackupError):
            self.finalized()
        with self.assertRaises(ProductionBackupError):
            self.cold()
        with self.assertRaises(ProductionBackupError):
            self.binding().proof(self.holder)

    def test_cold_sidecar_cannot_be_created_after_snapshot_submit_intent(self):
        from a6_snapshot_window_producer import INTENT
        self.book.seal(INTENT, {"existing": True})
        with self.assertRaises(ProductionBackupError):
            self.cold()
        self.assertFalse((self.destination / fresh.ADDITIONAL_COLD).exists())

    def test_signed_primary_receipt_must_match_cold_evidence(self):
        self.cold()
        self.primary()
        for key in ("manifestSha256", "logicalSha256", "journalSha256", "voluntaryExitSha256"):
            prior = self.record[key]
            self.record[key] = "f" * 64
            with self.subTest(key=key), self.assertRaises(ProductionBackupError):
                self.finalized()
            self.record[key] = prior
        self.assertFalse((self.destination / fresh.ADDITIONAL_FINAL).exists())
        self.finalized()

    def test_tampered_or_replayed_final_sidecar_and_holder_refuse(self):
        self.cold()
        self.primary()
        self.finalized()
        other = copy.deepcopy(self.holder)
        other["State"]["FinishedAt"] = "2026-12-22T01:03:00Z"
        with self.assertRaises(ProductionBackupError):
            self.binding().proof(other)
        self.mutate(fresh.ADDITIONAL_FINAL, lambda d: d.update(window="different-cold-window"))
        with self.assertRaises(ProductionBackupError):
            self.binding().proof(self.holder)

    def test_intent_changed_after_seal_or_legacy_origin_cannot_pass(self):
        self.cold()
        self.primary()
        self.finalized()
        self.mutate(fresh._COMPLETED_INTENT, lambda d: d["additional"].update(name="odisseu-a6-jvm-rollback-000000000000"))
        with self.assertRaises(ProductionBackupError):
            self.binding().proof(self.holder)
        self.mutate(fresh.ATTEMPT, lambda d: d.update(failedWindow=WINDOW))
        with self.assertRaises(ProductionBackupError):
            self.binding().proof(self.holder)


if __name__ == "__main__":
    unittest.main(verbosity=2)
