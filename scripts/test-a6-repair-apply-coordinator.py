"""Coordinator contract tests; only synthetic root books and fake subprocesses."""
from contextlib import ExitStack
from functools import partial
import os
import hashlib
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

    def write_claim(self,staged=True):
        self.book.seal(a.WRITE_STARTED,{"kind":"a6-repair-apply-write-started-v1",
            "window":self.window,"expected":self.aggregate,"binding":self.binding,"imageDigest":x.IMAGE,
            "generation":self.generation.name,"codeSha256":dict(x.CODE),
            "containerName":x.writer_name(self.window),**a.NO_AUTHORITY})

        if staged:
            claim=self.book.read(a.WRITE_STARTED);boot="12345678-abcd-abcd-abcd-123456789abc";cid="9"*64
            self.book.seal(x.STAGED_RECORD,{"kind":"a6-repair-apply-writer-created-v1","writeClaimSha256":digest(claim),
                "containerId":cid,"containerDefinitionSha256":"f"*64,"bootId":boot,
                "proofSha256":hashlib.sha256(x._proof_bytes(boot,cid)).hexdigest(),**a.NO_AUTHORITY})

    def perform(self,derive,apply):
        with patch.object(self.host,"drain"),patch.object(self.host,"cold",return_value=True), \
             patch.object(self.host,"reopen") as reopen,patch("a6_repair_apply_physical.physical_backup",return_value=self.physical), \
             patch.object(x,"derive",return_value=derive),patch.object(x,"apply",side_effect=apply) as writer, \
             patch.object(x,"writer_absent",return_value=True):
            try:self.host.perform(self.generation)
            except Exception as exc:return exc,reopen.call_count,writer.call_count
            return None,reopen.call_count,writer.call_count

    def test_origin_successor_one_shot_consumed_old_and_exact_result(self):
        # Synthetic root books only. Never touch the actual incident receipts.
        root=Book(a.ROOT,owner=os.geteuid())
        other=a.ROOT/"repair-apply-0241-successor-fixture";other.mkdir(mode=0o700)
        book=Book(other,owner=os.geteuid());old_generation="7"*64
        old=a._origin_claim(other.name,old_generation)
        old_sha=digest(old)
        (a.ROOT/"repair-seq12-origin-claim.json").unlink()
        (a.ROOT/a.CLAIM).unlink()
        root.seal("repair-seq12-origin-claim.json",{"window":other.name,"claimSha256":old_sha})
        book.seal(a.ORIGIN_CLAIM,old)
        with patch.object(a,"OLD_ORIGIN_WINDOW",other.name),patch.object(a,"OLD_ORIGIN_GENERATION",old_generation),patch.object(a,"OLD_ORIGIN_CLAIM_SHA",old_sha):
            with self.assertRaises(ValueError):a._claim_origin_successor(other,self.generation.name,lambda:False,lambda _:True)
            self.assertIsNone(root.read(a.ORIGIN_SUCCESSOR_ROOT))
            self.assertIsNone(book.read(a.ORIGIN_SUCCESSOR_CLAIM))
            book.seal(a.ORIGIN_RESULT,{"unexpected":True})
            with self.assertRaises(ValueError):a._claim_origin_successor(other,self.generation.name,lambda:True,lambda _:True)
            (other/a.ORIGIN_RESULT).unlink()
            claim=a._claim_origin_successor(other,self.generation.name,lambda:True,lambda _:True)
            self.assertEqual(book.read(a.ORIGIN_CLAIM),old)
            self.assertEqual(root.read("repair-seq12-origin-claim.json"),{"window":other.name,"claimSha256":old_sha})
            with self.assertRaises(ValueError):a._origin_receipt(other,self.generation.name)
            with self.assertRaises(ValueError):a._claim_origin_successor(other,self.generation.name,lambda:True,lambda _:True)
            bad={"kind":"a6-repair-apply-origin-successor-result-v1","claimSha256":digest(claim),"aggregate":self.aggregate,**a.NO_AUTHORITY}
            book.seal(a.ORIGIN_SUCCESSOR_RESULT,bad)
            with self.assertRaises(ValueError):a._origin_receipt(other,self.generation.name)
            (other/a.ORIGIN_SUCCESSOR_RESULT).unlink()
            result={**bad,"aggregate":self.old_aggregate}
            book.seal(a.ORIGIN_SUCCESSOR_RESULT,result)
            self.assertEqual(a._origin_receipt(other,self.generation.name),result)
            self.assertIsNone(root.read(a.CLAIM))
            self.assertIsNone(book.read(a.INTENT))
            self.assertTrue(all(result[k] is False for k in a.NO_AUTHORITY))
            with self.assertRaises(ValueError):a._origin_receipt(other,"9"*64)
            with patch.object(a,"OLD_ORIGIN_CLAIM_SHA","0"*64),self.assertRaises(ValueError):a._origin_receipt(other,self.generation.name)

    def test_third_resource_origin_exact_two_consumed_claims_and_one_shot(self):
        root=Book(a.ROOT,owner=os.geteuid())
        other=a.ROOT/"repair-apply-0241-third-fixture";other.mkdir(mode=0o700)
        book=Book(other,owner=os.geteuid());first_gen="7"*64;second_gen="8"*64
        first=a._origin_claim(other.name,first_gen);first_sha=digest(first)
        (a.ROOT/"repair-seq12-origin-claim.json").unlink()
        (a.ROOT/a.CLAIM).unlink()
        root.seal("repair-seq12-origin-claim.json",{"window":other.name,"claimSha256":first_sha})
        book.seal(a.ORIGIN_CLAIM,first)
        with patch.object(a,"OLD_ORIGIN_WINDOW",other.name),patch.object(a,"OLD_ORIGIN_GENERATION",first_gen),patch.object(a,"OLD_ORIGIN_CLAIM_SHA",first_sha):
            second=a._successor_claim(other,second_gen);second_sha=digest(second)
            book.seal(a.ORIGIN_SUCCESSOR_CLAIM,second)
            root.seal(a.ORIGIN_SUCCESSOR_ROOT,{"window":other.name,"claimSha256":second_sha})
            with patch.object(a,"SECOND_ORIGIN_GENERATION",second_gen),patch.object(a,"SECOND_ORIGIN_CLAIM_SHA",second_sha),patch.object(x,"COMMITMENT_PROTOCOL","EAVT_TYPED_STREAM_V2",create=True):
                for key,value in (("SECOND_ORIGIN_CLAIM_SHA","0"*64),("OLD_ORIGIN_CLAIM_SHA","0"*64),("SECOND_ORIGIN_GENERATION","0"*64)):
                    with patch.object(a,key,value),self.assertRaises(ValueError):
                        a._claim_origin_resource(other,self.generation.name,lambda:True,lambda _:True)
                for gen in (first_gen,second_gen):
                    with self.assertRaises(ValueError):a._claim_origin_resource(other,gen,lambda:True,lambda _:True)
                with patch.object(x,"COMMITMENT_PROTOCOL","wrong"),self.assertRaises(ValueError):
                    a._claim_origin_resource(other,self.generation.name,lambda:True,lambda _:True)
                for name in (a.ORIGIN_RESULT,a.ORIGIN_SUCCESSOR_RESULT,a.INTENT,"executor-work-uncertain",a.ORIGIN_RESOURCE_CLAIM):
                    book.seal(name,{"unexpected":True})
                    with self.assertRaises(ValueError):a._claim_origin_resource(other,self.generation.name,lambda:True,lambda _:True)
                    (other/name).unlink()
                for stable,absent in ((False,True),(True,False)):
                    with self.assertRaises(ValueError):a._claim_origin_resource(other,self.generation.name,lambda:stable,lambda _:absent)
                self.assertIsNone(root.read(a.ORIGIN_RESOURCE_ROOT))
                claim=a._claim_origin_resource(other,self.generation.name,lambda:True,lambda _:True)
                self.assertEqual(book.read(a.ORIGIN_CLAIM),first)
                self.assertEqual(book.read(a.ORIGIN_SUCCESSOR_CLAIM),second)
                self.assertEqual(claim["commitmentProtocol"],"EAVT_TYPED_STREAM_V2")
                self.assertEqual(root.read(a.ORIGIN_RESOURCE_ROOT),{"window":other.name,"claimSha256":digest(claim)})
                with self.assertRaises(ValueError):a._origin_receipt(other,self.generation.name)
                with self.assertRaises(ValueError):a._claim_origin_resource(other,self.generation.name,lambda:True,lambda _:True)
                result={"kind":"a6-repair-apply-origin-resource-result-v1","claimSha256":digest(claim),
                         "aggregate":self.old_aggregate,"commitmentProtocol":"EAVT_TYPED_STREAM_V2",**a.NO_AUTHORITY}
                for bad in ({**result,"commitmentProtocol":"wrong"},{**result,"aggregate":self.aggregate},{**result,"releaseAuthority":True}):
                    book.seal(a.ORIGIN_RESOURCE_RESULT,bad)
                    with self.assertRaises(ValueError):a._origin_receipt(other,self.generation.name)
                    (other/a.ORIGIN_RESOURCE_RESULT).unlink()
                book.seal(a.ORIGIN_RESOURCE_RESULT,result)
                self.assertEqual(a._origin_receipt(other,self.generation.name),result)
                with self.assertRaises(ValueError):a._origin_receipt(other,"9"*64)
                self.assertIsNone(root.read(a.CLAIM))
                self.assertIsNone(book.read(a.INTENT))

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

    def test_applied_requires_exact_staged_receipt_and_binds_history(self):
        self.book.seal(a.FRESH,self.fresh);self.write_claim(staged=False)
        with patch.object(self.host,"cold",return_value=True):
            with self.assertRaises(ValueError):self.host._seal_result(self.applied,self.aggregate,self.binding)
        self.assertIsNone(self.book.read(a.RESULT))
        self.write_claim()
        staged=self.book.read(x.STAGED_RECORD)
        for key,value in (("writeClaimSha256","0"*64),("proofSha256","0"*64),("bootId","invalid"),
                          ("containerDefinitionSha256","bad"),("releaseAuthority",0)):
            (self.dest/x.STAGED_RECORD).unlink()
            self.book.seal(x.STAGED_RECORD,{**staged,key:value})
            with patch.object(self.host,"cold",return_value=True),self.assertRaises(ValueError):
                self.host._seal_result(self.applied,self.aggregate,self.binding)
            self.assertIsNone(self.book.read(a.RESULT))
        (self.dest/x.STAGED_RECORD).unlink();self.book.seal(x.STAGED_RECORD,staged)
        with patch.object(self.host,"cold",return_value=True):self.host._seal_result(self.applied,self.aggregate,self.binding)
        self.assertEqual(a._outcome(self.book,self.intent)["stagedReceiptSha256"],digest(staged))
        (self.dest/x.STAGED_RECORD).unlink()
        self.book.seal(x.STAGED_RECORD,{**staged,"containerDefinitionSha256":"e"*64})
        with self.assertRaises(ValueError):a._outcome(self.book,self.intent)

    def test_mismatched_writer_result_never_reopens(self):
        def wrong(*args,**kwargs):
            self.write_claim();return {**self.applied,"beforeHistoryDatomsSha256":"0"*64}
        result,reopened,writes=self.perform(self.aggregate,wrong)
        self.assertIsNotNone(result)
        self.assertEqual((reopened,writes),(0,1))
        self.assertIsNone(self.book.read(a.RESULT))

    def test_recovery_verifies_no_write_without_repeating(self):
        self.book.seal(a.FRESH,self.fresh);self.write_claim(staged=False)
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

    def test_actual_root_journal_and_applied_reopen_evidence(self):
        directory=self.dest/"quiescence";directory.mkdir(mode=0o700)
        self.stack.enter_context(patch.object(a,"_private_root_file",side_effect=lambda p,*_:p.read_bytes()))
        self.stack.enter_context(patch("a6_window_journal._now",return_value="2026-12-24T21:00:10Z"))
        j=WindowJournal(directory,self.window,{"vmHostname":a.VM["hostname"],"destination":self.window,
                                               "v3Protocol":"REPAIR_APPLY_PHYSICAL_ONLY_V1"})
        j.note("repair_apply_attempt_opened");j.note("repair_apply_node_maintenance_requested");j.note("repair_apply_node_quiescent")
        old=self.prior["state"]["jvm"]
        before={"containerId":old["containerId"],"startedAt":old["startedAt"],"restartCount":0}
        stopped={**before,"running":False,"exitCode":143,"pid":0,"finishedAt":"2026-12-24T21:00:10Z"}
        j.intent(a.OP,shutdown=True,service="jvm",before=before,signal="SIGTERM",phase="quiescent",active=0)
        j.done(a.OP,service="jvm",voluntaryExit=True,exit=stopped)
        self.book.seal(a.PHYSICAL_STARTED,{"journal":j.snapshot(),"exit":stopped})
        self.book.seal(a.FRESH,self.fresh);self.write_claim()
        with patch.object(self.host,"cold",return_value=True):self.host._seal_result(self.applied,self.aggregate,self.binding)
        j.note("repair_apply_jvm_reopen_requested")
        started="2026-12-24T21:00:10.100Z"
        j.note("repair_apply_runtime_reopened",whatsappReady=True,jvmStartedAt=started,jvmRestartCount=0)
        live={**self.prior["state"],"jvm":{**old,"startedAt":started}}
        receipt={"kind":"a6-repair-apply-reopen-v1","intentSha256":digest(self.intent),
                 "journalSha256":digest(j.data),"physicalReceiptSha256":digest(self.physical),
                 "applyReceiptSha256":digest(self.book.read(a.RESULT)),"applied":True,**a.NO_AUTHORITY}
        self.book.seal(a.REOPEN,receipt)
        proof=a.apply_reopen_check(self.window,self.prior,live)
        self.assertTrue(proof["applied"] and proof["strictAuditPass"] and proof["singleMirrorCas"])
        self.assertEqual(proof["strictAuditSha256"],self.applied["auditSha256"])
        self.assertEqual(proof["originSha256"],self.aggregate["originSha256"])
        self.assertTrue(all(proof[k] is False for k in a.NO_AUTHORITY))
        with self.assertRaises(ValueError):
            a.apply_reopen_check(self.window,self.prior,{**live,"jvm":{**live["jvm"],"startedAt":"2026-12-24T21:01:10Z"}})

    def test_derive_and_result_reject_extra_data(self):
        with self.assertRaises(ValueError):a._derive_shape({**self.aggregate,"privateRow":"synthetic"})
        with self.assertRaises(ValueError):a._result_shape({**self.applied,"privateRow":"synthetic"},self.aggregate)
        with self.assertRaises(ValueError):a._result_shape({**self.applied,"afterHistoryDatomsSha256":
                    self.aggregate["historyDatomsSha256"]},self.aggregate)

if __name__=="__main__":unittest.main()
