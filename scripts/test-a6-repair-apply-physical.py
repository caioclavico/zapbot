"""Synthetic filesystem only: no host, Docker, GCE, production volume or data."""
import os
import hashlib
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from dataclasses import replace
import tempfile
import unittest
from unittest.mock import Mock, patch

import a6_repair_apply_physical as r
import a6_repair_physical as old
from a6_production_backup import ProductionBackupError
from a6_rollback_replacement import Book,source_fingerprint
from a6_mount_policy import Collection
from a6_production_contract import DATOMIC_VOLUME,VM
from a6_production_backup import _active_writer,_quiescence_reason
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
        self.dest = self.root / "repair-apply-0241-test-1"
        self.dest.mkdir(mode=0o700)
        mount=dict(Type="volume",Name=DATOMIC_VOLUME,Source=str(self.src),
                   Destination="/data/datomic-local",RW=True)
        self.previous=dict(Name="/odisseu-a6-jvm-previous",Id="e"*64,Image="sha256:"+"f"*64,
                           Mounts=[mount],RestartCount=0,
                           HostConfig=dict(RestartPolicy={"Name":"no"},Privileged=False,AutoRemove=False,
                                           Mounts=[dict(Type="volume",Source=DATOMIC_VOLUME,Target="/data/datomic-local")]),
                           State=dict(Status="exited",Running=False,Pid=0,Restarting=False,Dead=False,OOMKilled=False,
                                      Paused=False,Error="",ExitCode=143,StartedAt="2026-12-24T03:00:00Z",
                                      FinishedAt="2026-12-24T09:00:00Z"))
        self.intent = dict(kind=r.INTENT_KIND, window=self.dest.name,
                           baselineSequence=12, baselineSha256=r.BASELINE,
                           completedWindow=r.COMPLETED, priorWindow=r.PRIOR,
                           priorPhysicalReceiptSha256=r.PRIOR_PHYSICAL,inspectionReceiptSha256=r.INSPECTION,
                           originalPlanSha256=r.ORIGINAL_PLAN,originSha256="a"*64,
                           liveContainers={"node": "a"*64, "jvm": "b"*64},
                           checkpointSha256="c"*64, generation="d"*64,
                           startedAt="2026-12-24T19:00:00Z",
                           previousJvm=dict(containerId=self.previous["Id"],imageDigest=self.previous["Image"],
                                            fingerprint=source_fingerprint(self.previous)),**r.AUTHORITY)
        self.exit = dict(containerId="b"*64, running=False, pid=0, exitCode=143,
                         startedAt="2026-12-24T12:48:47Z",
                         finishedAt="2026-12-24T19:00:01Z", restartCount=0)
        self.journal = SimpleNamespace(data={
            "windowId": self.dest.name, "pending": None, "holdReleased": False,
            "deployComplete": False,"datomicRestored":False,"steps":[],"phaseHistory":["PREPARATION"],
            "binding":{"vmHostname":VM["hostname"],"imageSha":None,"jvmDigest":None,
                       "nodeDigest":None,"destination":self.dest.name,"v3Protocol":"REPAIR_APPLY_PHYSICAL_ONLY_V1"},
            "events": [{"kind": k} for k in ["repair_apply_attempt_opened",
                                           "repair_apply_node_maintenance_requested",
                                           "repair_apply_node_quiescent"]] +
            [dict(kind="intent", op="repair-apply-jvm-exit"),
             dict(kind="done", op="repair-apply-jvm-exit", service="jvm",
                  voluntaryExit=True, exit=self.exit)]})
        self.quiescence = Mock(side_effect=lambda: (self.journal, self.exit))
        self.stable = Mock(return_value=True)
        # Host observations injected only in tests. No generic source override
        # exists in the production function or CLI.
        docs=(
            dict(Name="/odisseu-a6-jvm", Id="b"*64, State={"Running":False},
                 Mounts=[mount],HostConfig={"Privileged":False},CapEff="0"),
            dict(Name="/odisseu-a6-node", Id="a"*64, State={"Running":True},Mounts=[]),
            self.previous)
        self.collection = Collection("docker-inspect-subprocess",docs,"","quiescent","quiescent",0,0,
                                     DATOMIC_VOLUME,"odisseu-a6-jvm")
        self.raw=docs
        self.start_patch(patch.multiple(
            old, ROOT_UID=os.geteuid(), REPAIR_ROOT=root/"old-private", DATOMIC_SOURCE=str(self.src),
            _collect=Mock(side_effect=lambda:(self.collection,dict(VM))),
            _raw_documents=Mock(side_effect=lambda:self.raw),
            _no_open_handles=Mock(), _mountinfo=Mock(return_value="1 0 0:1 / / rw - ext4 fixture rw\n"), _quiescence_reason=Mock(wraps=_quiescence_reason),
            _active_writer=Mock(wraps=_active_writer),admit=Mock(return_value={"admitted":True})))
        self.start_patch(patch.multiple(r,ROOT_UID=os.geteuid(),REPAIR_ROOT=self.root,
                                       DATOMIC_SOURCE=str(self.src),admit=Mock(return_value={"admitted":True})))
        # Build old private evidence entirely from synthetic fixture bytes.
        # Reconstruct old intent/witness in the original strict schema and
        # use the real prior API; patch only incident pin constants in tests.
        old.REPAIR_ROOT.mkdir(mode=0o700)
        self.old_dest=old.REPAIR_ROOT/r.PRIOR
        self.old_dest.mkdir(mode=0o700)
        old_intent=deepcopy(self.intent)
        for field in ("priorPhysicalReceiptSha256","inspectionReceiptSha256","originalPlanSha256","originSha256"):
            old_intent.pop(field)
        old_intent.update(kind=old.INTENT_KIND,window=self.old_dest.name,
                          baselineSequence=11,baselineSha256=old.BASELINE,priorWindow=old.PRIOR)
        old_book=Book(self.old_dest,owner=os.geteuid())
        old_book.seal(old.INTENT,old_intent)
        Book(old.REPAIR_ROOT,owner=os.geteuid()).seal("repair-seq11-claim.json",
                    {"window":self.old_dest.name,"intentSha256":digest(old_intent)})
        old_journal=deepcopy(self.journal.data)
        old_journal["windowId"]=self.old_dest.name
        for e in old_journal["events"]:
            e["kind"]=e["kind"].replace("repair_apply_","repair_")
            if "op" in e:e["op"]="repair-proof-jvm-exit"
        old_journal["binding"]["destination"]=self.old_dest.name
        old_journal["binding"]["v3Protocol"]="REPAIR_PHYSICAL_ONLY_V1"
        old_result=old.physical_backup(self.old_dest,stable=lambda:True,intent=old_intent,
                     quiescence=lambda:(SimpleNamespace(data=old_journal),self.exit))
        old_claim={"kind":"a6-repair-inspection-claim-v1",**r.AUTHORITY}
        old_book.seal("repair-inspection-claim.json",old_claim)
        inspect_result={"kind":"a6-repair-inspection-result-v1","claimSha256":digest(old_claim),
                        "baselineSequence":12,"baselineSha256":r.BASELINE,
                        "physicalReceiptSha256":digest(old_result),
                        "aggregate":{"status":"MIRROR_ONLY_CANDIDATE","blocked":1,
                                     "reason":"partial-v3-progress","planSha256":r.ORIGINAL_PLAN},**r.AUTHORITY}
        old_book.seal("repair-inspection-result.json",inspect_result)
        self.start_patch(patch.multiple(r,PRIOR_PHYSICAL=digest(old_result),INSPECTION=digest(inspect_result)))
        self.intent.update(priorPhysicalReceiptSha256=r.PRIOR_PHYSICAL,inspectionReceiptSha256=r.INSPECTION)
        Book(self.dest,owner=os.geteuid()).seal(r.INTENT,self.intent)
        Book(self.root,owner=os.geteuid()).seal(r.CLAIM,{"window":self.dest.name,"intentSha256":digest(self.intent)})
        old._active_writer.reset_mock()



    def start_patch(self, p):
        p.start()
        self.addCleanup(p.stop)

    def execute(self):
        return r.physical_backup(self.dest, stable=self.stable, intent=self.intent,
                                 quiescence=self.quiescence)

    def verify(self):
        return r.verify_physical_receipt(self.dest, self.intent,
                                         digest(self.journal.data), digest(self.exit))

    def test_same_device_nested_bind_refused(self):
        mount="1 0 0:1 / / rw - ext4 fixture rw\n2 1 0:1 /fixture "+str(self.src/"nested")+" rw - ext4 fixture rw\n"
        with patch.object(old,"_mountinfo",return_value=mount),self.assertRaises(ProductionBackupError):self.execute()
        self.assertFalse((self.dest/"data").exists())

    def test_missing_claim_refused(self):
        (self.root/r.CLAIM).unlink()
        with self.assertRaises(ProductionBackupError):self.execute()
        self.assertFalse((self.dest/"data").exists())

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
        old._collect.reset_mock()
        self.assertEqual(self.verify(), result)
        old._collect.assert_not_called()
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
        cases = [(self.stable, False), (old._quiescence_reason, "writes_in_flight"),
                 (old._active_writer, "datomic_writable"), (r.admit, {"admitted": False})]
        for mock,value in cases:
            original=mock.return_value
            mock.return_value=value
            with self.assertRaises(ProductionBackupError):
                self.execute()
            mock.return_value=original
        old._no_open_handles.side_effect=ProductionBackupError("source_open_handle")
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

    def test_exact_predecessor_filter_and_unknown_holder(self):
        # The intended predecessor is excluded only from the targeted
        # quiescence check. The full inventory is passed to writer checks.
        self.execute()
        self.assertIn(self.previous, old._active_writer.call_args_list[0].args[0])
        self.assertNotIn(self.previous, r.admit.call_args.args[0].documents)
        self.assertEqual(len(r.admit.call_args.args[0].documents),2)

    def test_unknown_stopped_holder_refused(self):
        unknown={**self.previous,"Id":"1"*64,"Name":"/odisseu-a6-jvm-unknown"}
        self.raw=(*self.raw,unknown)
        self.collection=replace(self.collection,documents=self.raw)
        with self.assertRaises(ProductionBackupError):
            self.execute()
        self.assertFalse((self.dest/r.STARTED).exists())

    def test_unknown_active_holder_cannot_hide(self):
        unknown={**self.previous,"Id":"1"*64,"Name":"/odisseu-a6-jvm-unknown",
                 "State":{"Running":True}}
        self.raw=(*self.raw,unknown)
        with self.assertRaises(ProductionBackupError):
            self.execute()
        self.assertFalse((self.dest/r.STARTED).exists())

    def test_previous_fingerprint_drift(self):
        self.previous["State"]["FinishedAt"]="2026-12-24T09:01:00Z"
        with self.assertRaises(ProductionBackupError):
            self.execute()
        self.assertFalse((self.dest/r.STARTED).exists())

    def test_prior_tamper_and_distinct_copy(self):
        old_data=self.old_dest/"data/synthetic.datomic"
        old_bytes=old_data.read_bytes()
        (self.src/"synthetic.datomic").write_bytes(b"fresh synthetic state")
        result=self.execute()
        self.assertEqual(old_data.read_bytes(),old_bytes)
        self.assertEqual((self.dest/"data/synthetic.datomic").read_bytes(),b"fresh synthetic state")
        self.assertEqual(result["priorPhysicalReceiptSha256"],r.PRIOR_PHYSICAL)
        self.assertEqual(self.verify(),result)
        old_data.write_bytes(b"tampered prior")
        with self.assertRaises(ProductionBackupError):
            self.verify()

    def test_old_inspector_claim_missing_refused(self):
        (self.old_dest/"repair-inspection-claim.json").unlink()
        with self.assertRaises(ProductionBackupError):
            self.execute()
        self.assertFalse((self.dest/r.STARTED).exists())

    def test_wrong_protocol_refused(self):
        self.journal.data["binding"]["v3Protocol"]="REPAIR_PHYSICAL_ONLY_V1"
        with self.assertRaises(ProductionBackupError):
            self.execute()
        self.assertFalse((self.dest/r.STARTED).exists())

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
