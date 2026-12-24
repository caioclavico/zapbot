#!/usr/bin/env python3
"""Synthetic tests only. The production history and physical proof are mocked
at the root-verifier boundary; real canonical archive and pointer logic is used."""
import copy
import os
import json
from pathlib import Path
import tempfile
import types
import sys
import unittest
from contextlib import ExitStack
from unittest.mock import patch

import a6_operational_baseline as b


class ApplyBaseline(unittest.TestCase):
    def setUp(self):
        self.stack=ExitStack()
        self.addCleanup(self.stack.close)
        self.root=Path(self.stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.active=self.root/"active.json"
        self.origin=self.root/"origin.json"
        self.archive=self.root/"archive"
        self.archive.mkdir()
        self.origin.write_bytes(b"{}")
        state={"vm":{"instance":"synthetic"},"hold":"true","recoveryPending":False,
               "topology":"canonical","botVersion":"0.24.0",
               "provenance":{"kind":b.NORMAL_SUCCESS,"windowId":b.REPAIR_APPLY_COMPLETED_WINDOW,
                  "liveContainers":{"node":"a"*64,"jvm":"b"*64}},
               "jvm":{"containerId":"b"*64,"imageDigest":"sha256:"+"d"*64,
                  "startedAt":"2026-12-24T12:00:00Z","restartCount":0},
               "node":{"containerId":"a"*64,"imageDigest":"sha256:"+"e"*64,
                  "startedAt":"2026-12-24T11:00:00Z","restartCount":0},
               "exclusivity":{"exclusive":True},"approvedAnnouncement":{"groupCount":1},
               "persistence":{k:{"path":"/"+k,"verified":True} for k in ("session","datomic","nodeData")}}
        self.prior={"kind":b.KIND,"sequence":12,"sealedAt":"2026-12-24T12:01:00Z",
               "originBaselinePath":str(self.origin),"originBaselineSha256":b.sha256_bytes(self.origin.read_bytes()),
               "previousBaselinePath":"/synthetic","previousBaselineSha256":"f"*64,
               "state":state,b.REPAIR_REOPEN_FIELD:{"repairWindow":b.REPAIR_APPLY_PRIOR_WINDOW,
                  "evidence":{"physicalBackupVerified":True,"jvmShutdown":True,
                  "physicalReceiptSha256":b.REPAIR_APPLY_OLD_PHYSICAL_SHA256,
                  "snapshotAuthority":False,"rollbackAuthority":False,"repairAuthority":False,"releaseAuthority":False}}}
        self.prior["baselineSha256"]=b.sha256_json(self.prior)
        self.raw=b.canonical_bytes(self.prior)
        self.active.write_bytes(self.raw)
        self.live=copy.deepcopy(state)
        self.live["jvm"]["startedAt"]="2026-12-24T13:00:00Z"
        self.window="repair-apply-0241-fixture"
        self.hold="true"
        self.lock=True
        self.evidence={"maintenanceWindow":self.window,"completedWindow":b.REPAIR_APPLY_COMPLETED_WINDOW,
               "priorBaselineSha256":self.prior["baselineSha256"],
               "liveContainers":self.prior["state"]["provenance"]["liveContainers"],
               "inspectionReceiptSha256":b.REPAIR_APPLY_INSPECTION_SHA256,
               "oldPlanSha256":b.REPAIR_APPLY_OLD_PLAN_SHA256,"originSha256":"0"*64,
               "intentSha256":"1"*64,"reopenJournalSha256":"2"*64,"receiptSha256":"3"*64,
               "physicalReceiptSha256":"4"*64,"applyReceiptSha256":"5"*64,"strictAuditSha256":"6"*64,
               "physicalBackupVerified":True,"jvmShutdown":True,"applied":True,"noWriteVerified":False,
               "strictAuditPass":True,"singleMirrorCas":True,"nonTargetPreserved":True,
               "snapshotAuthority":False,"rollbackAuthority":False,"repairAuthority":False,"releaseAuthority":False}
        self.module=types.SimpleNamespace(apply_reopen_check=lambda *args:copy.deepcopy(self.evidence))
        self.stack.enter_context(patch.dict(sys.modules,{"a6_repair_apply":self.module}))
        self.stack.enter_context(patch.object(b,"ROOT_UID",os.geteuid()))
        self.stack.enter_context(patch.object(b,"REPAIR_APPLY_PREDECESSOR_SHA256",self.prior["baselineSha256"]))
        self.stack.enter_context(patch.object(b,"_private_root_file",lambda path,*a:Path(path).read_bytes()))
        self.stack.enter_context(patch.object(b,"_write_once_root",self.write_once))
        self.stack.enter_context(patch.object(b,"_atomic_replace_root",lambda path,value,**kw:Path(path).write_bytes(value)))
        self.original_history=b._normal_success_prior
        self.stack.enter_context(patch.object(b,"_normal_success_prior",lambda path,*a,**kw:b._checked_seal(Path(path).read_bytes())))
        self.original_observe=b.observe_validated_state
        self.observe=self.stack.enter_context(patch.object(b,"observe_validated_state",side_effect=lambda **kw:copy.deepcopy(self.live)))
        self.args={"active_path":self.active,"archive_dir":self.archive,"origin_path":self.origin,
                   "hold_reader":lambda:self.hold}
        self.auth=b.REPAIR_APPLY_AUTHORIZATION+":"+self.window+":"+self.prior["baselineSha256"]

    def write_once(self,path,value,**kw):
        with Path(path).open("xb") as out:
            out.write(value)

    def seal(self,**kw):
        return b.reseal_repair_applied_reopened(**{**self.args,"repair_window":self.window,"authorization":self.auth,
                                            "locks_held":lambda:self.lock,**kw})

    def test_exact_application_archive_and_normal_verify_but_no_authority(self):
        with self.assertRaisesRegex(b.BaselineError,"baseline_repair_only_release_refused"):
            b.verify_active_baseline(**self.args)
        result=self.seal()
        self.assertEqual(result["sequence"],13)
        self.assertFalse(result["releaseAuthority"])
        doc=json.loads(self.active.read_bytes())
        self.assertEqual(Path(doc["previousBaselinePath"]).read_bytes(),self.raw)
        self.assertEqual(doc[b.REPAIR_APPLIED_FIELD]["evidence"],self.evidence)
        self.assertNotIn(b.REPAIR_REOPEN_FIELD,doc)
        verified=b.verify_active_baseline(**self.args)
        self.assertTrue(verified["verified"])
        self.assertTrue(verified["repairApplied"])
        self.assertFalse(verified["snapshotAuthority"])
        self.assertTrue(self.seal()["idempotent"])
        with self.assertRaises(b.BaselineError): self.seal(repair_window="repair-apply-0241-second")
        with self.assertRaises(b.BaselineError): self.seal(authorization="x")
        self.evidence["receiptSha256"]="9"*64
        with self.assertRaises(b.BaselineError): self.seal()
        with self.assertRaises(b.BaselineError): b.verify_active_baseline(**self.args)

    def test_application_negative_contracts_no_write(self):
        for key,value in (("snapshotAuthority",True),("releaseAuthority",True),("repairAuthority",0),
                          ("rollbackAuthority",True),("priorBaselineSha256","9"*64),("originSha256",None),
                          ("oldPlanSha256","9"*64),("inspectionReceiptSha256","9"*64),
                          ("physicalReceiptSha256",None),("physicalReceiptSha256",b.REPAIR_APPLY_OLD_PHYSICAL_SHA256),
                          ("jvmShutdown",False),("strictAuditPass",False),("nonTargetPreserved",False),
                          ("singleMirrorCas",False),("noWriteVerified",True),("strictAuditSha256",None),("applyReceiptSha256",None),
                          ("reopenJournalSha256",None),("maintenanceWindow","repair-apply-0241-other")):
            with self.subTest(key=key):
                original=self.evidence[key];self.evidence[key]=value
                try:
                    with self.assertRaises(b.BaselineError): self.seal()
                    self.assertEqual(self.active.read_bytes(),self.raw)
                    self.assertEqual(list(self.archive.iterdir()),[])
                finally:self.evidence[key]=original
        self.live["jvm"]["containerId"]="c"*64
        with self.assertRaises(b.BaselineError): self.seal()

    def test_abort_before_write_default_verify_blocked(self):
        self.evidence.update(applied=False,singleMirrorCas=False,strictAuditPass=False,nonTargetPreserved=False,noWriteVerified=True,
                             applyReceiptSha256=None,strictAuditSha256=None)
        result=self.seal()
        self.assertFalse(result["repairApplied"])
        self.assertNotIn(b.REPAIR_APPLIED_FIELD,json.loads(self.active.read_bytes()))
        self.assertTrue(self.seal()["idempotent"])
        with self.assertRaisesRegex(b.BaselineError,"baseline_repair_only_release_refused"):
            b.verify_active_baseline(**self.args)
        with self.assertRaisesRegex(b.BaselineError,"baseline_repair_only_release_refused"):
            self.original_observe(**self.args)
        self.assertTrue(b.verify_active_baseline(**self.args,allow_repair_only=True)["repairOnly"])

    def test_abort_before_shutdown_same_runtime_only(self):
        self.evidence.update(applied=False,singleMirrorCas=False,strictAuditPass=False,nonTargetPreserved=False,noWriteVerified=True,
                             applyReceiptSha256=None,strictAuditSha256=None,jvmShutdown=False,
                             physicalBackupVerified=False,physicalReceiptSha256=None)
        with self.assertRaises(b.BaselineError): self.seal()
        self.live["jvm"]=copy.deepcopy(self.prior["state"]["jvm"])
        result=self.seal()
        self.assertTrue(result["repairOnly"])

    def test_verified_no_write_after_uncertain_writer_blocks_release(self):
        self.evidence.update(applied=False,singleMirrorCas=False,strictAuditPass=False,
                             nonTargetPreserved=True,strictAuditSha256=None,noWriteVerified=False)
        with self.assertRaises(b.BaselineError):self.seal()
        self.evidence["noWriteVerified"]=True
        self.evidence["nonTargetPreserved"]=False
        with self.assertRaises(b.BaselineError):self.seal()
        self.evidence["nonTargetPreserved"]=True
        self.assertFalse(self.seal()["repairApplied"])
        with self.assertRaisesRegex(b.BaselineError,"baseline_repair_only_release_refused"):
            b.verify_active_baseline(**self.args)

    def test_ambiguous_write_no_abort_and_no_seal(self):
        def blocked(*a):raise ValueError("write_uncertain")
        self.module.apply_reopen_check=blocked
        with self.assertRaises(b.BaselineError): self.seal()
        self.assertEqual(self.active.read_bytes(),self.raw)

    def test_lock_loss_during_archive_and_recovery(self):
        real=b._write_once_root
        def held_flip(path,value,**kw):
            real(path,value,**kw)
            if Path(path).name.startswith("baseline-repair-apply-"):self.lock=False
        with patch.object(b,"_write_once_root",side_effect=held_flip):
            with self.assertRaises(b.BaselineError): self.seal()
        self.assertEqual(self.active.read_bytes(),self.raw)
        self.lock=True
        self.hold="false"
        with self.assertRaises(b.BaselineError):self.seal()
        self.hold="true"
        self.assertEqual(self.seal()["sequence"],13)
        self.assertEqual(len(list(self.archive.iterdir())),2)

    def test_archive_tamper_refused(self):
        self.seal()
        doc=json.loads(self.active.read_bytes())
        Path(doc["previousBaselinePath"]).write_bytes(self.raw+b" ")
        with self.assertRaises(b.BaselineError): b.verify_active_baseline(**self.args)

    def test_actual_historical_dispatch_checks_applied_edge_before_snapshot(self):
        self.seal()
        applied=b._checked_seal(self.active.read_bytes())
        prior_path=Path(applied["previousBaselinePath"])
        # Exercise the actual historical dispatch for both the applied record
        # and its later snapshot edge. At the seq12 boundary alone trust the
        # pre-existing lineage fixture; existing suite covers it in full.
        def history(path,*args,**kwargs):
            if Path(path)==prior_path:
                return b._checked_seal(Path(path).read_bytes())
            return self.original_history(path,*args,**kwargs)
        snapshot_sha=b.sha256_bytes(self.active.read_bytes())
        snapshot_path=self.archive/("snapshot-predecessor-"+snapshot_sha+".json")
        snapshot_path.write_bytes(self.active.read_bytes())
        live=copy.deepcopy(self.live);live["jvm"]["startedAt"]="2026-12-24T14:00:00Z"
        body={"kind":b.KIND,"sequence":14,"sealedAt":"2026-12-24T14:01:00Z",
              "originBaselinePath":str(self.origin),"originBaselineSha256":self.prior["originBaselineSha256"],
              "previousBaselinePath":str(snapshot_path),"previousBaselineSha256":snapshot_sha,
              "state":live,"completedSnapshotReopen":{"snapshotWindow":"cold-repaired-fixture","evidence":{
                  "maintenanceWindow":"cold-repaired-fixture","completedWindow":b.REPAIR_APPLY_COMPLETED_WINDOW,
                  "priorBaselineSha256":applied["baselineSha256"],
                  "liveContainers":applied["state"]["provenance"]["liveContainers"],
                  "attemptSha256":"7"*64,"reopenJournalSha256":"8"*64,"snapshotProofSha256":"9"*64}}}
        successor={**body,"baselineSha256":b.sha256_json(body)}
        self.active.write_bytes(b.canonical_bytes(successor))
        with patch.object(b,"_normal_success_prior",side_effect=history):
            self.assertEqual(history(self.active,self.archive,self.origin),successor)
            self.evidence["originSha256"]="9"*64
            with self.assertRaises(b.BaselineError):history(self.active,self.archive,self.origin)

    def test_no_direct_normal_success_parent_transition(self):
        self.seal()
        raw=self.active.read_bytes()
        with self.assertRaisesRegex(b.BaselineError,"baseline_repair_only_release_refused"):
            b._verify_normal_success_transition({"predecessor":raw,"journal":b"{}","window":"gha-2"},
                {},{},None,None,{},None,None,self.active,self.archive,self.origin)


if __name__=="__main__":
    unittest.main()
