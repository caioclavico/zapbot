"""Coordinator contract tests; only synthetic root books and fake subprocesses."""
from contextlib import ExitStack
from functools import partial
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

import a6_repair_apply as a
import a6_repair_apply_executor as x
from a6_rollback_replacement import Book
from a6_snapshot_backup import digest
from a6_window_journal import WindowJournal


class CoordinatorTests(unittest.TestCase):
    def setUp(self):
        self.stack=ExitStack();self.addCleanup(self.stack.close)
        root=Path(self.stack.enter_context(tempfile.TemporaryDirectory())).resolve()/"repair-root"
        root.mkdir(mode=0o700);self.window="repair-apply-0241-test"
        self.dest=root/self.window;self.dest.mkdir(mode=0o700)
        self.book=Book(self.dest,owner=os.geteuid())
        self.generation=root/("a"*64)
        self.aggregate={"status":"MIRROR_ONLY_CANDIDATE","originSha256":"b"*64,
                        "planSha256":"c"*64,"currentDatomsSha256":"d"*64,
                        "historyDatomsSha256":"e"*64,"preBasisTx":1234}
        self.old_aggregate={**self.aggregate,"planSha256":a.OLD_PLAN,
                            "currentDatomsSha256":"f"*64,"historyDatomsSha256":"1"*64,"preBasisTx":1200}
        self.stack.enter_context(patch.object(a,"ROOT",root))
        self.stack.enter_context(patch.object(a,"Book",partial(Book,owner=os.geteuid())))
        self.stack.enter_context(patch("a6_repair_apply_physical._prior_evidence"))
        self.prior={"sequence":12,"baselineSha256":a.SEAL,
            "state":{"botVersion":"0.24.0","hold":"true","topology":"canonical","recoveryPending":False,
                     "provenance":{"kind":"canonical-completed-deploy-v1","windowId":a.COMPLETED,
                                   "checkpointSha256":"2"*64,"rollbackContainers":{"jvm":"3"*64},
                                   "liveContainers":{"node":"4"*64,"jvm":"5"*64}},
                     "jvm":{"containerId":"5"*64,"imageDigest":x.IMAGE,"startedAt":"2026-12-24T20:22:03Z","restartCount":0},
                     "node":{"containerId":"4"*64,"imageDigest":"sha256:"+"6"*64,"startedAt":"2026-12-24T09:39:16Z","restartCount":0}},
            "completedRepairReopen":{"repairWindow":a.PRIOR,"evidence":{"physicalBackupVerified":True,
                          "physicalReceiptSha256":a.PRIOR_PHYSICAL,**a.NO_AUTHORITY}}}
        previous={"containerId":"3"*64,"imageDigest":"sha256:"+"7"*64,"fingerprint":"8"*64}
        self.stack.enter_context(patch.object(a,"_historical_success_root_binding",return_value=({"rollbackJvmDigest":previous["imageDigest"]},{},{})))
        claim=a._origin_claim(self.window,self.generation.name)
        self.book.seal(a.ORIGIN_CLAIM,claim)
        Book(root,owner=os.geteuid()).seal("repair-seq12-origin-claim.json",{"window":self.window,"claimSha256":digest(claim)})
        self.origin={"kind":"a6-repair-apply-origin-result-v1","claimSha256":digest(claim),
                     "aggregate":self.old_aggregate,**a.NO_AUTHORITY}
        self.book.seal(a.ORIGIN_RESULT,self.origin)
        self.intent=a._intent(self.window,self.prior,self.generation.name,"2026-12-24T21:00:00Z",previous,self.origin)
        self.book.seal(a.INTENT,self.intent)
        Book(root,owner=os.geteuid()).seal(a.CLAIM,{"window":self.window,"intentSha256":digest(self.intent)})
        self.physical={"kind":"synthetic-physical","intentSha256":digest(self.intent),**a.NO_AUTHORITY}
        self.book.seal(a.PHYSICAL,self.physical)
        self.stack.enter_context(patch.object(a,"_physical_receipt",return_value=self.physical))
        self.host=a.ApplyHost(self.dest,self.intent,self.prior,lambda:True)
        self.applied={"status":"APPLIED_VERIFIED","originSha256":self.aggregate["originSha256"],
                     "planSha256":self.aggregate["planSha256"],"preBasisTx":self.aggregate["preBasisTx"],
                     "beforeCurrentDatomsSha256":self.aggregate["currentDatomsSha256"],
                     "beforeHistoryDatomsSha256":self.aggregate["historyDatomsSha256"],
                     "afterCurrentDatomsSha256":"9"*64,"afterHistoryDatomsSha256":"a"*64,
                     "auditSha256":"b"*64,"txProofSha256":"c"*64}
        self.fresh=a._fresh_record(self.intent,self.physical,self.aggregate)
        self.binding=a._binding(self.intent,self.physical,self.fresh)

    def write_claim(self):
        self.book.seal(a.WRITE_STARTED,{"kind":"a6-repair-apply-write-started-v1",
            "window":self.window,"expected":self.aggregate,"binding":self.binding,"imageDigest":x.IMAGE,
            "generation":self.generation.name,"codeSha256":dict(x.CODE),
            "containerName":x.writer_name(self.window),**a.NO_AUTHORITY})

    def perform(self,derive,apply):
        with patch.object(self.host,"drain"),patch.object(self.host,"cold",return_value=True), \
             patch.object(self.host,"reopen") as reopen,patch("a6_repair_apply_physical.physical_backup",return_value=self.physical), \
             patch.object(x,"derive",return_value=derive),patch.object(x,"apply",side_effect=apply) as writer, \
             patch.object(x,"writer_absent",return_value=True):
            try:self.host.perform(self.generation)
            except Exception as exc:return exc,reopen.call_count,writer.call_count
            return None,reopen.call_count,writer.call_count

    def test_old_plan_pinned_and_new_plan_origin_distinct(self):
        self.assertEqual(a._origin_receipt(self.dest,self.generation.name),self.origin)
        self.assertNotEqual(self.aggregate["planSha256"],self.old_aggregate["planSha256"])
        self.assertEqual(self.aggregate["originSha256"],self.old_aggregate["originSha256"])

    def test_prewrite_origin_mismatch_aborts_and_reopens(self):
        result,reopened,writes=self.perform({**self.aggregate,"originSha256":"0"*64},lambda *_:None)
        self.assertIsNotNone(result)
        self.assertEqual((reopened,writes),(1,0))
        self.assertIsNone(self.book.read(a.WRITE_STARTED))

    def test_unknown_writer_outcome_never_reopens_or_retries(self):
        def uncertain(*args,**kwargs):
            self.write_claim();raise TimeoutError("fixture transport")
        result,reopened,writes=self.perform(self.aggregate,uncertain)
        self.assertIsNotNone(result)
        self.assertEqual((reopened,writes),(0,1))
        self.assertIsNone(self.book.read(a.RESULT))
        with self.assertRaises(ValueError):a._outcome(self.book,self.intent)

    def test_verified_single_write_result_then_reopen(self):
        def success(*args,**kwargs):
            self.write_claim();return self.applied
        result,reopened,writes=self.perform(self.aggregate,success)
        self.assertIsNone(result)
        self.assertEqual((reopened,writes),(1,1))
        proof=a._outcome(self.book,self.intent)
        self.assertEqual(proof["aggregate"],self.applied)
        self.assertTrue(all(proof[k] is False for k in a.NO_AUTHORITY))

    def test_mismatched_writer_result_never_reopens(self):
        def wrong(*args,**kwargs):
            self.write_claim();return {**self.applied,"beforeHistoryDatomsSha256":"0"*64}
        result,reopened,writes=self.perform(self.aggregate,wrong)
        self.assertIsNotNone(result)
        self.assertEqual((reopened,writes),(0,1))
        self.assertIsNone(self.book.read(a.RESULT))

    def test_recovery_verifies_no_write_without_repeating(self):
        self.book.seal(a.FRESH,self.fresh);self.write_claim()
        no_write={**self.aggregate,"status":"NO_WRITE_VERIFIED"}
        with patch.object(self.host,"cold",return_value=True),patch.object(x,"writer_absent",return_value=True), \
             patch.object(x,"verify_after",return_value=no_write) as inspect,patch.object(x,"apply") as apply, \
             patch.object(self.host,"reopen") as reopen:
            self.host.recover(self.generation)
            inspect.assert_called_once();apply.assert_not_called();reopen.assert_called_once()
        self.assertEqual(a._outcome(self.book,self.intent)["aggregate"],no_write)

    def test_recovery_consumed_never_retries(self):
        self.book.seal(a.FRESH,self.fresh);self.write_claim()
        self.book.seal(a.RECOVERY_STARTED,{"kind":"a6-repair-apply-recovery-v1",
                     "writeClaimSha256":digest(self.book.read(a.WRITE_STARTED)),**a.NO_AUTHORITY})
        with patch.object(self.host,"cold",return_value=True),patch.object(x,"writer_absent",return_value=True), \
             patch.object(x,"verify_after") as inspect,patch.object(self.host,"reopen") as reopen:
            with self.assertRaises(ValueError):self.host.recover(self.generation)
            inspect.assert_not_called();reopen.assert_not_called()

    def test_derive_and_result_reject_extra_data(self):
        with self.assertRaises(ValueError):a._derive_shape({**self.aggregate,"privateRow":"synthetic"})
        with self.assertRaises(ValueError):a._result_shape({**self.applied,"privateRow":"synthetic"},self.aggregate)
        with self.assertRaises(ValueError):a._result_shape({**self.applied,"afterHistoryDatomsSha256":
                    self.aggregate["historyDatomsSha256"]},self.aggregate)

if __name__=="__main__":unittest.main()
