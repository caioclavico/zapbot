#!/usr/bin/env python3
"""Synthetic repair-only closure tests. Never read the VM or production data."""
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


class RepairBaseline(unittest.TestCase):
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
               "provenance":{"kind":b.NORMAL_SUCCESS,"windowId":"gha-1",
                  "liveContainers":{"node":"a"*64,"jvm":"b"*64}},
               "jvm":{"containerId":"b"*64,"imageDigest":"sha256:"+"d"*64,
                  "startedAt":"2026-12-24T12:00:00Z","restartCount":0},
               "node":{"containerId":"a"*64,"imageDigest":"sha256:"+"e"*64,
                  "startedAt":"2026-12-24T11:00:00Z","restartCount":0},
               "exclusivity":{"exclusive":True},"approvedAnnouncement":{"groupCount":1},
               "persistence":{k:{"path":"/"+k,"verified":True} for k in ("session","datomic","nodeData")}}
        self.prior={"kind":b.KIND,"sequence":11,"sealedAt":"2026-12-24T12:01:00Z",
               "originBaselinePath":str(self.origin),"originBaselineSha256":b.sha256_bytes(self.origin.read_bytes()),
               "previousBaselinePath":"/synthetic","previousBaselineSha256":"f"*64,
               "state":state,"completedSnapshotAbortedReopen":{"snapshotWindow":"cold-0241-20261224-01",
                  "evidence":{"snapshotAuthority":False}}}
        self.prior["baselineSha256"]=b.sha256_json(self.prior)
        self.raw=b.canonical_bytes(self.prior)
        self.active.write_bytes(self.raw)
        self.live=copy.deepcopy(state)
        self.live["jvm"]["startedAt"]="2026-12-24T13:00:00Z"
        self.window="repair-0241-fixture"
        self.hold="true"
        self.lock=True
        self.evidence={"maintenanceWindow":self.window,"completedWindow":"gha-1",
               "priorBaselineSha256":self.prior["baselineSha256"],
               "liveContainers":self.prior["state"]["provenance"]["liveContainers"],
               "intentSha256":"1"*64,"reopenJournalSha256":"2"*64,"receiptSha256":"3"*64,
               "physicalReceiptSha256":"4"*64,"physicalBackupVerified":True,"jvmShutdown":True,
               "snapshotAuthority":False,"rollbackAuthority":False,"repairAuthority":False,"releaseAuthority":False}
        self.module=types.SimpleNamespace(repair_reopen_check=lambda *args:copy.deepcopy(self.evidence))
        self.stack.enter_context(patch.dict(sys.modules,{"a6_repair_backup":self.module}))
        self.stack.enter_context(patch.object(b,"ROOT_UID",os.geteuid()))
        self.stack.enter_context(patch.object(b,"REPAIR_PREDECESSOR_SHA256",self.prior["baselineSha256"]))
        # Real canonical encoding/archive paths and CAS; mock trusted root host
        # observation and historical pre-existing normal-success chain only.
        self.stack.enter_context(patch.object(b,"_private_root_file",lambda path,*a:Path(path).read_bytes()))
        self.stack.enter_context(patch.object(b,"_write_once_root",self.write_once))
        self.stack.enter_context(patch.object(b,"_atomic_replace_root",lambda path,value,**kw:Path(path).write_bytes(value)))
        self.stack.enter_context(patch.object(b,"_normal_success_prior",lambda path,*a,**kw:b._checked_seal(Path(path).read_bytes())))
        self.original_observe=b.observe_validated_state
        self.observe=self.stack.enter_context(patch.object(b,"observe_validated_state",side_effect=lambda **kw:copy.deepcopy(self.live)))
        self.args={"active_path":self.active,"archive_dir":self.archive,"origin_path":self.origin,
                   "hold_reader":lambda:self.hold}
        self.auth=b.REPAIR_REOPEN_AUTHORIZATION+":"+self.window+":"+self.prior["baselineSha256"]

    def write_once(self,path,value,**kw):
        with Path(path).open("xb") as out:
            out.write(value)

    def seal(self,**kw):
        return b.reseal_repair_reopened(**{**self.args,"repair_window":self.window,"authorization":self.auth,
                                            "locks_held":lambda:self.lock,**kw})

    def test_closes_repair_only_and_replay_is_exact(self):
        result=self.seal()
        self.assertEqual(result["sequence"],12)
        self.assertFalse(result["releaseAuthority"])
        doc=json.loads(self.active.read_bytes())
        self.assertEqual(Path(doc["previousBaselinePath"]).read_bytes(),self.raw)
        self.assertEqual(doc[b.REPAIR_REOPEN_FIELD]["evidence"],self.evidence)
        self.assertNotIn("completedSnapshotAbortedReopen",doc)
        verified=b.verify_active_baseline(**self.args,allow_repair_only=True)
        self.assertTrue(verified["verified"])
        self.assertFalse(verified["snapshotAuthority"])
        with self.assertRaisesRegex(b.BaselineError,"baseline_repair_only_release_refused"):
            b.verify_active_baseline(**self.args)
        with self.assertRaisesRegex(b.BaselineError,"baseline_repair_only_release_refused"):
            self.original_observe(**self.args)
        self.assertTrue(self.seal()["idempotent"])
        with self.assertRaises(b.BaselineError): self.seal(repair_window="repair-0241-second")
        with self.assertRaises(b.BaselineError): self.seal(authorization="x")
        self.evidence["receiptSha256"]="9"*64
        with self.assertRaises(b.BaselineError): self.seal()
        with self.assertRaises(b.BaselineError): b.verify_active_baseline(**self.args,allow_repair_only=True)

    def test_all_authority_and_binding_drift_denied_before_write(self):
        for key,value in (("snapshotAuthority",True),("releaseAuthority",True),("repairAuthority",0),
                          ("rollbackAuthority",True),("priorBaselineSha256","0"*64),
                          ("physicalReceiptSha256",None),("jvmShutdown",False),
                          ("reopenJournalSha256",None),("maintenanceWindow","repair-0241-other")):
            with self.subTest(key=key):
                original=self.evidence[key]
                self.evidence[key]=value
                try:
                    with self.assertRaises(b.BaselineError): self.seal()
                    self.assertEqual(self.active.read_bytes(),self.raw)
                    self.assertEqual(list(self.archive.iterdir()),[])
                finally:
                    self.evidence[key]=original
        self.live["jvm"]["containerId"]="c"*64
        with self.assertRaises(b.BaselineError): self.seal()

    def test_abort_before_shutdown_same_runtime_only(self):
        self.evidence.update(jvmShutdown=False,physicalBackupVerified=False,physicalReceiptSha256=None)
        with self.assertRaises(b.BaselineError): self.seal()
        self.live["jvm"]=copy.deepcopy(self.prior["state"]["jvm"])
        result=self.seal()
        self.assertFalse(json.loads(self.active.read_bytes())[b.REPAIR_REOPEN_FIELD]["evidence"]["physicalBackupVerified"])
        self.assertTrue(self.seal()["idempotent"])

    def test_lock_or_hold_loss_after_archive_prevents_pointer_swap(self):
        real=b._write_once_root
        def held_flip(path,value,**kw):
            real(path,value,**kw)
            if Path(path).name.startswith("baseline-repair-"):
                self.lock=False
        with patch.object(b,"_write_once_root",side_effect=held_flip):
            with self.assertRaises(b.BaselineError): self.seal()
        self.assertEqual(self.active.read_bytes(),self.raw)
        self.lock=True
        self.hold="false"
        with self.assertRaises(b.BaselineError): self.seal()
        self.hold="true"
        self.assertEqual(self.seal()["sequence"],12)
        self.assertEqual(len(list(self.archive.iterdir())),2)

    def test_archive_and_current_tamper_fail_closed(self):
        self.seal()
        doc=json.loads(self.active.read_bytes())
        Path(doc["previousBaselinePath"]).write_bytes(self.raw+b" ")
        with self.assertRaises(b.BaselineError): b.verify_active_baseline(**self.args,allow_repair_only=True)


if __name__=="__main__":
    unittest.main()
