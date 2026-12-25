#!/usr/bin/env python3
"""Exact successor fixtures: local synthetic roots only, no Docker or VM."""
import copy
import importlib.util
import os
from pathlib import Path
import unittest
from unittest.mock import patch
from contextlib import ExitStack
from functools import partial
import tempfile
from types import SimpleNamespace

import a6_operational_baseline as b
import a6_repair_apply as a
import a6_repair_apply_physical as p
import a6_repair_apply_executor as x
from a6_rollback_replacement import Book
from a6_snapshot_backup import digest


def fixture_module(name):
    file=Path(__file__).with_name(name)
    spec=importlib.util.spec_from_file_location(name.replace("-","_"),file)
    mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
    return mod


class NextBaseline(unittest.TestCase):
    def setUp(self):
        self.f=fixture_module("test-a6-repair-apply-baseline.py").ApplyBaseline()
        self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.stack=ExitStack();self.addCleanup(self.stack.close)
        f=self.f
        f.window=b.REPAIR_APPLY_ABORTED_WINDOW
        f.auth=b.REPAIR_APPLY_AUTHORIZATION+":"+f.window+":"+f.prior["baselineSha256"]
        f.evidence.update(maintenanceWindow=f.window,applied=False,singleMirrorCas=False,
                          strictAuditPass=False,nonTargetPreserved=True,noWriteVerified=True,
                          strictAuditSha256=None)
        self.old_evidence=copy.deepcopy(f.evidence)
        old=f.seal()
        self.assertEqual(old["sequence"],13)
        self.old_raw=f.active.read_bytes();self.old=b._checked_seal(self.old_raw)
        pins={"REPAIR_APPLY_NEXT_BASELINE_SHA256":self.old["baselineSha256"],
              "REPAIR_APPLY_ABORT_RECEIPT_SHA256":f.evidence["applyReceiptSha256"],
              "REPAIR_APPLY_ABORT_PHYSICAL_SHA256":f.evidence["physicalReceiptSha256"],
              "REPAIR_APPLY_ABORT_REOPEN_SHA256":f.evidence["receiptSha256"],
              "REPAIR_APPLY_ABORT_JOURNAL_SHA256":f.evidence["reopenJournalSha256"],
              "REPAIR_APPLY_ABORT_INTENT_SHA256":f.evidence["intentSha256"],
              "REPAIR_APPLY_NEXT_ORIGIN_SHA256":f.evidence["originSha256"]}
        self.stack.enter_context(patch.multiple(b,**pins))
        self.old_archive=Path(self.old["previousBaselinePath"]);self.old_archive_raw=self.old_archive.read_bytes()
        f.live["jvm"]["startedAt"]="2026-12-25T13:00:00Z"
        self.new_evidence={**self.old_evidence,"maintenanceWindow":b.REPAIR_APPLY_NEXT_WINDOW,
                            "priorBaselineSha256":self.old["baselineSha256"],
                            "intentSha256":"a"*64,"reopenJournalSha256":"b"*64,"receiptSha256":"c"*64,
                            "physicalReceiptSha256":"d"*64,"applyReceiptSha256":"e"*64,
                            "strictAuditSha256":"f"*64,"applied":True,"strictAuditPass":True,
                            "singleMirrorCas":True,"noWriteVerified":False,**b._repair_apply_next_evidence_pins()}
        f.module.apply_reopen_check=lambda window,*args:copy.deepcopy(self.old_evidence if window==f.window else self.new_evidence)
        # Recurse through actual seq13->seq12 archived edge verification; the
        # older seq12 fixture chain is the only intentionally mocked boundary.
        def history(path,*args,**kwargs):
            doc=b._checked_seal(Path(path).read_bytes())
            if doc["sequence"]==12:return doc
            return f.original_history(path,*args,**kwargs)
        self.stack.enter_context(patch.object(b,"_normal_success_prior",side_effect=history))
        self.args={**f.args,"repair_window":b.REPAIR_APPLY_NEXT_WINDOW,
                   "authorization":b.REPAIR_APPLY_NEXT_AUTHORIZATION+":"+b.REPAIR_APPLY_NEXT_WINDOW+":"+self.old["baselineSha256"],
                   "locks_held":lambda:f.lock}

    def seal(self,**kw):return b.reseal_repair_applied_reopened(**{**self.args,**kw})

    def test_exact_archived_successor_and_only_new_window(self):
        with self.assertRaises(b.BaselineError):self.seal(authorization=b.REPAIR_APPLY_AUTHORIZATION+":"+b.REPAIR_APPLY_NEXT_WINDOW+":"+self.old["baselineSha256"])
        with self.assertRaises(b.BaselineError):self.seal(repair_window="repair-apply-0241-unrelated")
        result=self.seal();self.assertEqual(result["sequence"],14);self.assertTrue(result["repairApplied"])
        new=b._checked_seal(self.f.active.read_bytes())
        self.assertEqual(Path(new["previousBaselinePath"]).read_bytes(),self.old_raw)
        self.assertEqual(self.old_archive.read_bytes(),self.old_archive_raw)
        self.assertEqual(new["previousBaselineSha256"],b.sha256_bytes(self.old_raw))
        self.assertNotEqual(new["previousBaselineSha256"],self.old["baselineSha256"])
        self.assertEqual(new[b.REPAIR_APPLIED_FIELD]["evidence"],self.new_evidence)
        self.assertTrue(b.verify_active_baseline(**self.f.args)["repairApplied"])
        self.assertTrue(self.seal()["idempotent"])
        self.assertFalse(result["releaseAuthority"])
        with self.assertRaises(b.BaselineError):self.seal(repair_window="repair-apply-0241-third")
        self.old_archive.write_bytes(self.old_archive_raw+b" ")
        with self.assertRaises(b.BaselineError): b.verify_active_baseline(**self.f.args)

    def test_successor_refuses_changed_old_or_new_evidence(self):
        for key,value in (("noWriteVerified",False),("applied",True),("physicalReceiptSha256","9"*64),
                          ("originSha256","9"*64),("strictAuditPass",True),("receiptSha256","9"*64)):
            with self.subTest(key=key):
                saved=self.old_evidence[key];self.old_evidence[key]=value
                try:
                    with self.assertRaises(b.BaselineError):self.seal()
                    self.assertEqual(self.f.active.read_bytes(),self.old_raw)
                finally:self.old_evidence[key]=saved
        for key,value in (("originReceiptSha256","9"*64),("previousApplyNoWriteReceiptSha256","9"*64),
                          ("previousApplyPhysicalReceiptSha256","9"*64),("commitmentProtocol","V1"),
                          ("physicalReceiptSha256",b.REPAIR_APPLY_ABORT_PHYSICAL_SHA256),
                          ("releaseAuthority",True),("nonTargetPreserved",False)):
            with self.subTest(key=key):
                saved=self.new_evidence[key];self.new_evidence[key]=value
                try:
                    with self.assertRaises(b.BaselineError):self.seal()
                    self.assertEqual(self.f.active.read_bytes(),self.old_raw)
                finally:self.new_evidence[key]=saved

    def test_successor_no_write_stays_closed_and_blocks_more_windows(self):
        self.new_evidence.update(applied=False,strictAuditPass=False,singleMirrorCas=False,
                                 noWriteVerified=True,strictAuditSha256=None)
        result=self.seal();self.assertEqual(result["sequence"],14);self.assertFalse(result["repairApplied"])
        self.assertTrue(self.seal()["idempotent"])
        with self.assertRaisesRegex(b.BaselineError,"baseline_repair_only_release_refused"):
            b.verify_active_baseline(**self.f.args)
        self.assertTrue(b.verify_active_baseline(**self.f.args,allow_repair_only=True)["repairOnly"])
        with self.assertRaises(b.BaselineError):self.seal(repair_window=b.REPAIR_APPLY_ABORTED_WINDOW)
        with self.assertRaises(b.BaselineError):self.seal(repair_window="repair-apply-0241-third")


class NextPhysicalAndExecutor(unittest.TestCase):
    def setUp(self):
        self.f=fixture_module("test-a6-repair-apply-physical.py").Tests()
        self.f.setUp();self.addCleanup(self.f.doCleanups)
        f=self.f
        self.old=f.execute();self.old_dest=f.dest;self.old_intent=copy.deepcopy(f.intent)
        self.old_root_claim=Book(f.root,owner=os.geteuid()).read(p.CLAIM)
        self.old_data=(f.dest/"data/synthetic.datomic").read_bytes()
        self.old_journal=copy.deepcopy(f.journal.data)
        self.old_exit=copy.deepcopy(f.exit)
        f.dest=f.root/b.REPAIR_APPLY_NEXT_WINDOW;f.dest.mkdir(mode=0o700)
        f.src.joinpath("synthetic.datomic").write_bytes(b"fresh legitimate gameplay")
        self.preparation={"kind":"a6-repair-apply-next-preparation-v1","window":f.dest.name,
                           "baselineSequence":13,"baselineSha256":b.REPAIR_APPLY_NEXT_BASELINE_SHA256,
                           "generation":f.intent["generation"],**b._repair_apply_next_evidence_pins(),**p.AUTHORITY}
        self.book=Book(f.dest,owner=os.geteuid());self.root=Book(f.root,owner=os.geteuid())
        self.book.seal(b.REPAIR_APPLY_NEXT_PREPARE_RECORD,self.preparation)
        self.root.seal(b.REPAIR_APPLY_NEXT_PREPARE_CLAIM,{"window":f.dest.name,"claimSha256":digest(self.preparation)})
        f.intent.update(kind=b.REPAIR_APPLY_NEXT_INTENT_KIND,window=f.dest.name,baselineSequence=13,
                        baselineSha256=b.REPAIR_APPLY_NEXT_BASELINE_SHA256,originSha256=b.REPAIR_APPLY_NEXT_ORIGIN_SHA256,
                        preparationSha256=digest(self.preparation),**b._repair_apply_next_evidence_pins())
        self.book.seal(p.INTENT,f.intent)
        self.root.seal(b.REPAIR_APPLY_NEXT_CLAIM,{"window":f.dest.name,"intentSha256":digest(f.intent)})
        f.journal.data["windowId"]=f.dest.name
        f.journal.data["binding"].update(destination=f.dest.name,v3Protocol=b.REPAIR_APPLY_NEXT_JOURNAL_PROTOCOL)

    def test_fresh_copies_and_exact_executor_binding(self):
        f=self.f;new=f.execute();self.assertEqual(new,f.verify())
        self.assertEqual((f.dest/"data/synthetic.datomic").read_bytes(),b"fresh legitimate gameplay")
        self.assertEqual((self.old_dest/"data/synthetic.datomic").read_bytes(),self.old_data)
        self.assertEqual(self.root.read(p.CLAIM),self.old_root_claim)
        self.assertEqual(p.verify_physical_receipt(self.old_dest,self.old_intent,digest(self.old_journal),digest(self.old_exit)),self.old)
        expected={"status":"MIRROR_ONLY_CANDIDATE","originSha256":b.REPAIR_APPLY_NEXT_ORIGIN_SHA256,
                  "planSha256":"2"*64,"currentDatomsSha256":"3"*64,"historyDatomsSha256":"4"*64,"preBasisTx":42}
        fresh=a._fresh_record(f.intent,new,expected);self.book.seal(a.FRESH,fresh);binding=a._binding(f.intent,new,fresh)
        self.assertEqual(x._binding(self.book,self.root,f.dest.name,expected,binding),f.intent)
        with self.assertRaises(ValueError):x._binding(self.book,self.root,self.old_dest.name,expected,binding)
        with self.assertRaises(ValueError):x._binding(self.book,self.root,f.dest.name,{**expected,"originSha256":"0"*64},binding)
        with self.assertRaises(Exception):f.execute()

    def test_missing_second_claim_or_old_protocol_refused(self):
        f=self.f;claim_path=f.root/b.REPAIR_APPLY_NEXT_CLAIM;raw=claim_path.read_bytes();claim_path.unlink()
        with self.assertRaises(Exception): f.execute()
        self.assertFalse((f.dest/"data").exists());claim_path.write_bytes(raw);claim_path.chmod(0o600)
        f.journal.data["binding"]["v3Protocol"]="REPAIR_APPLY_PHYSICAL_ONLY_V1"
        with self.assertRaises(Exception): f.execute()
        self.assertFalse((f.dest/"data").exists());self.assertEqual(self.root.read(p.CLAIM),self.old_root_claim)


class NextCoordinator(unittest.TestCase):
    def setUp(self):
        self.stack=ExitStack();self.addCleanup(self.stack.close)
        root=Path(self.stack.enter_context(tempfile.TemporaryDirectory())).resolve()/"root";root.mkdir(mode=0o700)
        self.root=Book(root,owner=os.geteuid());self.dest=root/b.REPAIR_APPLY_ABORTED_WINDOW;self.dest.mkdir(mode=0o700)
        self.old=Book(self.dest,owner=os.geteuid());self.next=root/b.REPAIR_APPLY_NEXT_WINDOW
        self.stack.enter_context(patch.object(a,"ROOT",root))
        self.stack.enter_context(patch.object(a,"Book",partial(Book,owner=os.geteuid())))
        self.stack.enter_context(patch.object(p,"_prior_evidence"))
        prior={"sequence":13,"baselineSha256":b.REPAIR_APPLY_NEXT_BASELINE_SHA256,
               "state":{"botVersion":"0.24.0","topology":"canonical","hold":"true","recoveryPending":False,
                        "provenance":{"kind":b.NORMAL_SUCCESS,"windowId":b.REPAIR_APPLY_COMPLETED_WINDOW,
                                      "checkpointSha256":"1"*64,"liveContainers":{"node":"a"*64,"jvm":"b"*64},
                                      "rollbackContainers":{"jvm":"c"*64}},
                        "node":{"containerId":"a"*64},"jvm":{"containerId":"b"*64}}}
        evidence={"maintenanceWindow":b.REPAIR_APPLY_ABORTED_WINDOW,"completedWindow":b.REPAIR_APPLY_COMPLETED_WINDOW,
                   "priorBaselineSha256":b.REPAIR_APPLY_PREDECESSOR_SHA256,"liveContainers":prior["state"]["provenance"]["liveContainers"],
                   "intentSha256":b.REPAIR_APPLY_ABORT_INTENT_SHA256,"reopenJournalSha256":b.REPAIR_APPLY_ABORT_JOURNAL_SHA256,
                   "receiptSha256":b.REPAIR_APPLY_ABORT_REOPEN_SHA256,"physicalReceiptSha256":b.REPAIR_APPLY_ABORT_PHYSICAL_SHA256,
                   "inspectionReceiptSha256":b.REPAIR_APPLY_INSPECTION_SHA256,"applyReceiptSha256":b.REPAIR_APPLY_ABORT_RECEIPT_SHA256,
                   "originSha256":b.REPAIR_APPLY_NEXT_ORIGIN_SHA256,"oldPlanSha256":b.REPAIR_APPLY_OLD_PLAN_SHA256,"strictAuditSha256":None,
                   "applied":False,"singleMirrorCas":False,"strictAuditPass":False,"physicalBackupVerified":True,
                   "nonTargetPreserved":True,"jvmShutdown":True,"noWriteVerified":True,**a.NO_AUTHORITY}
        prior[b.REPAIR_APPLY_ABORTED_FIELD]={"repairWindow":b.REPAIR_APPLY_ABORTED_WINDOW,"evidence":evidence}
        self.prior=prior
        first=a._origin_claim(self.dest.name,a.OLD_ORIGIN_GENERATION);first_sha=digest(first)
        self.old.seal(a.ORIGIN_CLAIM,first);self.root.seal("repair-seq12-origin-claim.json",{"window":self.dest.name,"claimSha256":first_sha})
        self.stack.enter_context(patch.object(a,"OLD_ORIGIN_CLAIM_SHA",first_sha))
        second=a._successor_claim(self.dest,a.SECOND_ORIGIN_GENERATION);second_sha=digest(second)
        self.old.seal(a.ORIGIN_SUCCESSOR_CLAIM,second);self.root.seal(a.ORIGIN_SUCCESSOR_ROOT,{"window":self.dest.name,"claimSha256":second_sha})
        self.stack.enter_context(patch.object(a,"SECOND_ORIGIN_CLAIM_SHA",second_sha))
        third=a._resource_claim(self.dest,a.NEXT_ORIGIN_GENERATION);third_sha=digest(third)
        self.old.seal(a.ORIGIN_RESOURCE_CLAIM,third);self.root.seal(a.ORIGIN_RESOURCE_ROOT,{"window":self.dest.name,"claimSha256":third_sha})
        self.origin={"kind":"a6-repair-apply-origin-resource-result-v1","claimSha256":third_sha,
                     "aggregate":{"status":"MIRROR_ONLY_CANDIDATE","originSha256":b.REPAIR_APPLY_NEXT_ORIGIN_SHA256,
                                  "planSha256":a.OLD_PLAN,"currentDatomsSha256":"d"*64,"historyDatomsSha256":"e"*64,"preBasisTx":42},
                     "commitmentProtocol":b.REPAIR_APPLY_NEXT_PROTOCOL,**a.NO_AUTHORITY}
        self.old.seal(a.ORIGIN_RESOURCE_RESULT,self.origin)
        for mod in (a,b):self.stack.enter_context(patch.object(mod,"REPAIR_APPLY_NEXT_ORIGIN_RECEIPT_SHA256",digest(self.origin)))
        self.old_apply_claim={"window":self.dest.name,"intentSha256":b.REPAIR_APPLY_ABORT_INTENT_SHA256}
        self.root.seal(a.CLAIM,self.old_apply_claim)
        self.previous={"containerId":"c"*64,"imageDigest":"sha256:"+"7"*64,"fingerprint":"8"*64}
        self.stack.enter_context(patch.object(a,"_historical_success_root_binding",return_value=({"rollbackJvmDigest":self.previous["imageDigest"]},{},{})))
        self.gen="f"*64

    def test_read_only_old_origin_new_prepare_and_intent_never_reset(self):
        self.assertEqual(a._next_origin(self.prior),self.origin)
        self.assertFalse(self.next.exists())
        with self.assertRaises(ValueError):a._next_prepare(self.prior,self.gen,self.origin,lambda:False)
        self.assertIsNone(self.root.read(b.REPAIR_APPLY_NEXT_PREPARE_CLAIM))
        self.assertEqual(a._next_prepare(self.prior,self.gen,self.origin,lambda:True),a._next_preparation_read(self.prior,self.gen,self.origin))
        self.assertEqual(self.root.read(a.CLAIM),self.old_apply_claim)
        self.assertEqual(self.old.read(a.ORIGIN_RESOURCE_RESULT),self.origin)
        with self.assertRaises(ValueError):a._next_prepare(self.prior,self.gen,self.origin,lambda:True)
        intent=a._next_intent(self.prior,self.gen,"2026-12-25T16:00:00Z",self.previous,self.origin)
        self.assertEqual(intent["window"],b.REPAIR_APPLY_NEXT_WINDOW)
        self.assertEqual(intent["originSha256"],b.REPAIR_APPLY_NEXT_ORIGIN_SHA256)
        self.assertEqual(intent["previousApplyNoWriteReceiptSha256"],b.REPAIR_APPLY_ABORT_RECEIPT_SHA256)
        self.assertTrue(all(intent[k] is False for k in a.NO_AUTHORITY))
        self.assertIsNone(self.root.read(b.REPAIR_APPLY_NEXT_CLAIM))
        with self.assertRaises(ValueError):a._next_intent(self.prior,"4"*64,"2026-12-25T16:00:00Z",self.previous,self.origin)
        with self.assertRaises(ValueError):a._next_intent(self.prior,self.gen,"2026-12-25T16:00:00Z",self.previous,{**self.origin,"releaseAuthority":True})
        with patch.object(a,"REPAIR_APPLY_NEXT_ORIGIN_RECEIPT_SHA256","0"*64),self.assertRaises(ValueError):a._next_origin(self.prior)

    def test_prior_no_write_and_generation_bound_before_prepare(self):
        for key,value in (("noWriteVerified",False),("applied",True),("physicalReceiptSha256","0"*64),
                          ("applyReceiptSha256","0"*64),("originSha256","0"*64),("releaseAuthority",True)):
            other=copy.deepcopy(self.prior);other[b.REPAIR_APPLY_ABORTED_FIELD]["evidence"][key]=value
            with self.assertRaises(b.BaselineError):a._next_origin(other)
            with self.assertRaises(b.BaselineError):a._next_prepare(other,self.gen,self.origin,lambda:True)
        with self.assertRaises(ValueError):a._next_prepare(self.prior,a.NEXT_ORIGIN_GENERATION,self.origin,lambda:True)
        self.assertFalse(self.next.exists())
        self.assertIsNone(self.root.read(b.REPAIR_APPLY_NEXT_PREPARE_CLAIM))


class NextAuthority(unittest.TestCase):
    def test_distinct_actions_refuse_v1_or_other_windows_before_host_access(self):
        for window,action,auth in ((b.REPAIR_APPLY_NEXT_WINDOW,"execute",a.AUTH),
                                  (b.REPAIR_APPLY_NEXT_WINDOW,"next-execute",a.AUTH),
                                  (b.REPAIR_APPLY_ABORTED_WINDOW,"next-execute",a.NEXT_EXECUTE_AUTH+":"+b.REPAIR_APPLY_NEXT_WINDOW+":"+b.REPAIR_APPLY_NEXT_BASELINE_SHA256)):
            with self.subTest(window=window,action=action):
                with patch.object(a.os,"geteuid",return_value=0),patch.object(a.os,"uname",return_value=SimpleNamespace(nodename=a.VM["hostname"])), \
                     patch.object(a,"_completed_existing_lock") as lock:
                    with self.assertRaises(a.ApplyGateError):a.main(window,auth,action=action)
                    lock.assert_not_called()


if __name__=="__main__":unittest.main()
