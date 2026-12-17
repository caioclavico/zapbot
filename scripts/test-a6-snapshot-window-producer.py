#!/usr/bin/env python3
"""Exercise only the new opening, submission, and operation seal, in real Docker."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from a6_fresh_snapshot_emission import ATTEMPT
from a6_rollback_replacement import Book
from a6_snapshot_backup import GCE, ProductionBackupError, digest
from a6_snapshot_window_producer import OPERATION, open_attempt, require_sealed, seal_completed
from a6_snapshot_window_host import HostWindow
from a6_window_journal import load

BASE=GCE+"projects/sandbox-project/"
ZONE=BASE+"zones/sandbox-zone/"
SRC={"id":"123456","name":"source-disk","selfLink":ZONE+"disks/source-disk","status":"READY"}
ORIGINAL={"Id":"b"*64,"Mounts":[{"Type":"volume","Name":"lab","Source":"/root/lab","RW":True,
                                "Destination":"/data/datomic-local"}]}


class Cloud:
    project,zone="sandbox-project","sandbox-zone"
    def __init__(self):
        self.creates=0
        self.result="DONE"
        self.edit_create=lambda row:row
        self.edit_live=lambda row:row
        self.edit_snapshot=lambda row:row
        self.source=dict(SRC)
    def disk(self,n):
        assert n==SRC["name"]
        return dict(self.source)
    def create_snapshot(self,attempt,origin,req):
        self.creates+=1
        assert origin=={k:SRC[k] for k in ("name","selfLink","id")}
        stamp=(datetime.now(timezone.utc)+timedelta(seconds=1)).isoformat()
        self.operation={"name":"operation-one","id":"112233","targetId":"222233","kind":"compute#operation",
                  "operationType":"insert","selfLink":BASE+"global/operations/operation-one",
                  "targetLink":BASE+"global/snapshots/"+attempt["snapshot"],"status":"RUNNING","insertTime":stamp}
        self.s={"id":"222233","name":attempt["snapshot"],"selfLink":self.operation["targetLink"],
                "sourceDisk":SRC["selfLink"],"sourceDiskId":SRC["id"],"status":"READY","creationTimestamp":stamp}
        return self.edit_create(dict(self.operation))
    def global_operation(self,n):
        assert n==self.operation["name"]
        return self.edit_live(dict(self.operation,status=self.result))
    def snapshot(self,n):
        assert n==self.s["name"]
        return self.edit_snapshot(dict(self.s))


class SnapshotProducerTests(unittest.TestCase):
    def setUp(self):
        t=TemporaryDirectory(); self.addCleanup(t.cleanup)
        self.path=Path(t.name)/"cold-window"
        self.cloud=Cloud()
    def open(self):
        return open_attempt(self.path,provider=self.cloud,source_disk=SRC["name"],failed_window="gha-20",
                            original=ORIGINAL,stable=lambda:True)
    def cold(self):
        a=Book(self.path).read(ATTEMPT)
        return {"attempt":digest(a),"finishedAt":a["startedAt"],"proof":"fixture"}
    def seal(self):
        return seal_completed(self.path,provider=self.cloud,source_disk=SRC["name"],cold_state=self.cold,
                              stable=lambda:True,timeout=0)
    def test_pending_then_sealed_once_and_consumed_by_host(self):
        report=self.open()
        self.assertTrue(report["attemptOpened"])
        self.assertEqual(load(self.path/"quiescence")["events"][-1]["kind"],"snapshot_attempt_opened")
        with self.assertRaisesRegex(ProductionBackupError,"attempt_reused"):
            self.open()
        self.cloud.result="RUNNING"
        with self.assertRaisesRegex(ProductionBackupError,"operation_pending"):
            self.seal()
        self.assertIsNone(Book(self.path).read(OPERATION))
        self.cloud.result="DONE"
        result=self.seal()
        self.assertTrue(result["snapshotOperationSealed"])
        self.assertEqual(self.cloud.creates,1)
        with self.assertRaisesRegex(ProductionBackupError,"operation_already_sealed"):
            self.seal()
        host=HostWindow(self.path)
        with patch.object(host,"cold_for_snapshot",self.cold), patch(
            "a6_snapshot_window_host.finish_snapshot_proof",return_value={"archiveLinked":True}
        ) as issuer:
            self.assertTrue(host.finish(provider=self.cloud,source_disk=SRC["name"],policy_dir=self.path,
                                       pinned_key="a"*64,stable=lambda:True)["archiveLinked"])
            self.assertEqual(issuer.call_args.kwargs["operation"],"operation-one")
            self.assertEqual(issuer.call_args.kwargs["nonce"],Book(self.path).read(ATTEMPT)["nonce"])
        self.cloud.edit_live=lambda x:dict(x,id="999999")
        with self.assertRaisesRegex(ProductionBackupError,"operation_identity_changed"):
            require_sealed(self.path,provider=self.cloud,source_disk=SRC["name"],cold_state=self.cold)

    def test_ambiguous_submission_does_not_try_again(self):
        self.open()
        def fail(o):raise ProductionBackupError("snapshot_window_create_transport_unknown")
        self.cloud.edit_create=fail
        with self.assertRaisesRegex(ProductionBackupError,"transport_unknown"):
            self.seal()
        with self.assertRaisesRegex(ProductionBackupError,"outcome_unconfirmed"):
            self.seal()
        self.assertEqual(self.cloud.creates,1)

    def test_old_operation_refused(self):
        self.open()
        self.cloud.edit_create=lambda x:dict(x,insertTime="2001-01-01T00:00:00Z")
        with self.assertRaisesRegex(ProductionBackupError,"operation_divergent"):
            self.seal()
        self.assertIsNone(Book(self.path).read(OPERATION))

    def test_cloud_error_refused(self):
        self.open()
        self.cloud.edit_live=lambda x:dict(x,error={"errors":[{"code":"FAILED"}]})
        with self.assertRaisesRegex(ProductionBackupError,"operation_divergent"):
            self.seal()
        self.assertIsNone(Book(self.path).read(OPERATION))

    def test_other_snapshot_refused(self):
        self.open()
        self.cloud.edit_create=lambda x:dict(x,targetLink=BASE+"global/snapshots/other")
        with self.assertRaisesRegex(ProductionBackupError,"operation_divergent"):
            self.seal()
        self.assertIsNone(Book(self.path).read(OPERATION))

    def test_origin_mismatch_refused(self):
        self.open()
        self.cloud.source["id"]="999"
        with self.assertRaisesRegex(ProductionBackupError,"attempt_origin_unbound"):
            self.seal()
        self.assertEqual(self.cloud.creates,0)

if __name__=="__main__":
    unittest.main(verbosity=2)
