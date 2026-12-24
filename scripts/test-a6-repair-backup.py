"""Root repair-only coordinator tests; exclusively synthetic temp books."""
from contextlib import ExitStack
from functools import partial
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import a6_repair_backup as repair
from a6_rollback_replacement import Book
from a6_snapshot_backup import digest
from a6_window_journal import WindowJournal


class CoordinatorTests(unittest.TestCase):
    def setUp(self):
        stack=ExitStack();self.addCleanup(stack.close)
        temp=Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        root=temp/"repair";root.mkdir(mode=0o700)
        self.window="repair-0241-test"
        self.dest=root/self.window;self.dest.mkdir(mode=0o700)
        self.book=Book(self.dest,owner=os.geteuid())
        self.prior={"sequence":repair.SEQ,"baselineSha256":repair.SEAL,
                    "state":{"hold":"true","topology":"canonical",
                    "provenance":{"kind":"canonical-completed-deploy-v1","windowId":repair.COMPLETED,
                                  "checkpointSha256":"c"*64,"rollbackContainers":{"jvm":"9"*64}},
                    "jvm":{"containerId":"a"*64,"imageDigest":"sha256:"+"d"*64,
                           "startedAt":"2026-01-01T00:00:00.000000001Z","restartCount":0},
                    "node":{"containerId":"b"*64,"imageDigest":"sha256:"+"e"*64,
                            "startedAt":"2026-01-01T00:00:01Z","restartCount":0}},
                    "completedSnapshotAbortedReopen":{"snapshotWindow":repair.PRIOR,
                             "evidence":{"snapshotAuthority":False}}}
        self.previous={"Id":"9"*64,"Image":"sha256:"+"8"*64,"Mounts":[{"Type":"volume","Name":"fixture","Source":"/fixture","Destination":"/data/datomic-local","RW":True}],"State":{"Status":"exited","Running":False,"Pid":0,"Restarting":False,"Dead":False,"OOMKilled":False,"Paused":False,"Error":"","StartedAt":"2025-01-01","FinishedAt":"2025-01-02"},"HostConfig":{"RestartPolicy":{"Name":"no"},"Privileged":False,"AutoRemove":False}}
        stack.enter_context(patch.object(repair,"_historical_success_root_binding",return_value=({"rollbackJvmDigest":self.previous["Image"]},{},{})))
        stack.enter_context(patch.object(repair,"clean_stopped"))
        self.previous_jvm={"containerId":self.previous["Id"],"imageDigest":self.previous["Image"],"fingerprint":repair.source_fingerprint(self.previous)}
        self.intent=repair._intent(self.window,self.prior,"f"*64,"2026-01-02T00:00:00Z",self.previous_jvm)
        self.book.seal(repair.INTENT,self.intent)
        Book(root,owner=os.geteuid()).seal(repair.CLAIM,
                 {"window":self.window,"intentSha256":digest(self.intent)})
        directory=self.dest/"quiescence";directory.mkdir(mode=0o700)
        self.journal=WindowJournal(directory,self.window,{"vmHostname":repair.VM["hostname"],
            "destination":self.window,"v3Protocol":"REPAIR_PHYSICAL_ONLY_V1"})
        stack.enter_context(patch("a6_window_journal._now",return_value="2026-01-02T00:00:10Z"))
        self.journal.note("repair_attempt_opened")
        stack.enter_context(patch.object(repair,"ROOT",root))
        stack.enter_context(patch.object(repair,"Book",partial(Book,owner=os.geteuid())))
        stack.enter_context(patch.object(repair,"_private_root_file",side_effect=lambda p,*_:p.read_bytes()))
        self.jv={"Id":"a"*64,"Image":"sha256:"+"d"*64,"RestartCount":0,
                 "State":{"Running":True,"StartedAt":self.prior["state"]["jvm"]["startedAt"]}}
        self.nd={"Id":"b"*64,"Image":"sha256:"+"e"*64,"RestartCount":0,
                 "State":{"Running":True,"StartedAt":self.prior["state"]["node"]["startedAt"]}}
        self.guard=True
        self.host=repair.RepairHost(self.dest,self.intent,self.prior,lambda:self.guard,
            inspect=lambda name:{repair.ACTIVE:self.jv,repair.NODE:self.nd,repair.ORIGINAL:self.previous}[name],
            runner=lambda argv:SimpleNamespace(returncode=0))
        stack.enter_context(patch.object(repair,"_runtime_health",return_value=(self.jv,self.nd)))
        stack.enter_context(patch("a6_maintenance_ops.jvm_status",return_value={"phase":"open"}))
        stack.enter_context(patch("a6_maintenance_ops.node_status",return_value={"phase":"open"}))
        self.resume_jvm=stack.enter_context(patch("a6_maintenance_ops.resume_jvm"))
        self.resume_node=stack.enter_context(patch("a6_maintenance_ops.resume_node"))

    def test_capacity_three_copies_and_no_mutation(self):
        source=self.dest.parent/"synthetic-source";source.mkdir()
        (source/"fixture").write_bytes(b"x"*100)
        before=list(self.dest.parent.iterdir())
        reserve=1024*1024*1024
        with patch.object(repair,"DATOMIC_SOURCE",str(source)),patch.object(repair,"ROOT_UID",os.geteuid()),\
             patch.object(repair.shutil,"disk_usage",return_value=SimpleNamespace(free=reserve+300)):
            result=repair._capacity_preflight()
            self.assertEqual(result["requiredBytes"],reserve+300)
            self.assertFalse(result["offHostDisasterBackup"])
        with patch.object(repair,"DATOMIC_SOURCE",str(source)),patch.object(repair,"ROOT_UID",os.geteuid()),\
             patch.object(repair.shutil,"disk_usage",return_value=SimpleNamespace(free=reserve+299)):
            with self.assertRaises(ValueError):repair._capacity_preflight()
        self.assertEqual(list(self.dest.parent.iterdir()),before)

    def test_before_drain_reopen_no_shutdown_no_authority(self):
        # No pause and no backup may be claimed merely by recovery.
        receipt=self.host.reopen()
        self.assertFalse(receipt["physicalBackupVerified"])
        self.assertTrue(all(receipt[k] is False for k in repair.NO_AUTHORITY))
        evidence=repair.repair_reopen_check(self.window,self.prior,self.prior["state"])
        self.assertFalse(evidence["jvmShutdown"])
        self.assertEqual(self.host.reopen(),receipt)
        self.resume_jvm.assert_called()
        self.resume_node.assert_called()

    def test_guard_drift_never_resumes_or_issues_receipt(self):
        self.guard=False
        with self.assertRaises(ValueError):self.host.reopen()
        self.resume_jvm.assert_not_called();self.resume_node.assert_not_called()
        self.assertIsNone(self.book.read(repair.REOPEN))

    def test_changed_node_rejected(self):
        self.nd["Id"]="f"*64
        with self.assertRaises(ValueError):self.host.reopen()
        self.resume_jvm.assert_not_called()
        self.assertIsNone(self.book.read(repair.REOPEN))

    def test_unknown_order_fails_closed(self):
        self.journal.note("snapshot_runtime_reopened")
        with self.assertRaises(ValueError):self.host.reopen()
        self.resume_jvm.assert_not_called()

    def test_uncertain_pending_never_resignals_or_reopens(self):
        self.journal.note("repair_node_maintenance_requested")
        self.journal.note("repair_node_quiescent")
        self.journal.intent(repair.OP,shutdown=True,service="jvm",
                            before={"containerId":"a"*64},signal="SIGTERM",
                            phase="quiescent",active=0)
        with patch.object(repair,"shutdown_state",return_value={"running":True}):
            with self.assertRaises(ValueError):self.host.reopen()
        self.resume_jvm.assert_not_called()
        self.assertIsNone(self.book.read(repair.REOPEN))

    def test_witnessed_shutdown_reopen_same_id_once(self):
        self.journal.note("repair_node_maintenance_requested")
        self.journal.note("repair_node_quiescent")
        old=self.prior["state"]["jvm"]
        stopped={"containerId":old["containerId"],"startedAt":old["startedAt"],
                 "finishedAt":"2026-01-02T00:00:10Z","restartCount":0,
                 "running":False,"pid":0,"exitCode":143}
        self.journal.intent(repair.OP,shutdown=True,service="jvm",
                            before={"containerId":old["containerId"],"startedAt":old["startedAt"],"restartCount":0},
                            signal="SIGTERM",phase="quiescent",active=0)
        self.journal.done(repair.OP,service="jvm",voluntaryExit=True,exit=stopped)
        self.jv["State"]["Running"]=False
        commands=[]
        def start(argv):
            commands.append(argv)
            self.assertEqual(argv,repair.JVM_PREFIX+["start",old["containerId"]])
            self.jv["State"].update(Running=True,StartedAt="2026-01-02T00:00:10.100Z")
            return SimpleNamespace(returncode=0)
        self.host.runner=start
        with patch.object(repair,"shutdown_state",return_value=stopped):
            result=self.host.reopen()
        live={**self.prior["state"],"jvm":{**old,"startedAt":self.jv["State"]["StartedAt"]}}
        checked=repair.repair_reopen_check(self.window,self.prior,live)
        self.assertTrue(checked["jvmShutdown"])
        self.assertFalse(checked["physicalBackupVerified"])
        self.assertEqual(self.host.reopen(),result)
        self.assertEqual(len(commands),1)

    def test_drain_naturally_settles_without_post(self):
        from unittest.mock import Mock
        status=Mock(side_effect=[{"phase":"draining","activeWrites":1},{"phase":"quiescent","activeWrites":0}])
        enter=Mock()
        with patch.object(repair.time,"sleep"):
            self.host._settle_draining(status,enter,"activeWrites")
        enter.assert_not_called()

    def test_drain_one_completion_after_zero(self):
        from unittest.mock import Mock
        status=Mock(side_effect=[{"phase":"draining","activeWrites":0},{"phase":"quiescent","activeWrites":0}])
        enter=Mock(side_effect=TimeoutError("simulated timeout"))
        self.host._settle_draining(status,enter,"activeWrites")
        enter.assert_called_once()

    def test_guard_changed_between_resumes(self):
        self.resume_jvm.side_effect=lambda *_:setattr(self,"guard",False)
        with self.assertRaises(ValueError):self.host.reopen()
        self.resume_node.assert_not_called()
        self.assertIsNone(self.book.read(repair.REOPEN))

    def test_copy_failure_finally_reopen(self):
        # Only the repair primitive is mocked, no production I/O.
        with patch.object(self.host,"drain"),patch("a6_repair_physical.physical_backup",side_effect=OSError("fixture")):
            with self.assertRaises(OSError):self.host.perform()
        self.assertFalse(self.book.read(repair.REOPEN)["physicalBackupVerified"])

    def test_unproven_receipt_rejected(self):
        self.host.reopen()
        with patch.object(repair,"_intent",return_value={**self.intent,"repairAuthority":True}):
            with self.assertRaises(ValueError):repair.repair_reopen_check(self.window,self.prior,self.prior["state"])

if __name__=="__main__":unittest.main()
