"""Synthetic tests only: no Docker, production path, or actual database."""
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from contextlib import ExitStack
from functools import partial

import a6_repair_apply_executor as ex
from a6_rollback_replacement import Book
from a6_snapshot_backup import digest

EXPECTED = {"originSha256":"1"*64,"planSha256":"2"*64,"currentDatomsSha256":"3"*64,
            "historyDatomsSha256":"4"*64,"preBasisTx":42}
DERIVE = {"status":"MIRROR_ONLY_CANDIDATE",**EXPECTED}
APPLIED = {
    "status":"APPLIED_VERIFIED","originSha256":"1"*64,"planSha256":"2"*64,"preBasisTx":42,
    "beforeCurrentDatomsSha256":"3"*64,"beforeHistoryDatomsSha256":"4"*64,
    "afterCurrentDatomsSha256":"5"*64,"afterHistoryDatomsSha256":"6"*64,
    "auditSha256":"7"*64,"txProofSha256":"8"*64,
}
NO_WRITE = {"status":"NO_WRITE_VERIFIED",**EXPECTED}


def encoded(value):
    return "startup fixture notice\n" + json.dumps(value,separators=(",",":")) + "\n"


class ParserTests(unittest.TestCase):
    def test_derive_commitments_exact(self):
        self.assertEqual(ex._result(encoded(DERIVE),"derive"),DERIVE)
        self.assertEqual(ex._result(encoded({"status":"UNPROVEN"}),"derive"),{"status":"UNPROVEN"})
        for field,value in (("extra","sensitive"),("preBasisTx",True),("preBasisTx",0),
                            ("preBasisTx",9007199254740992),("originSha256","not-a-hash")):
            with self.subTest(field=field,value=value):
                with self.assertRaises(ValueError):
                    ex._result(encoded({**DERIVE,field:value}),"derive")

    def test_duplicate_keys_refused(self):
        raw=json.dumps(DERIVE).replace('"status":','"status":"UNPROVEN","status":',1)
        with self.assertRaises(ValueError):
            ex._result(raw,"derive")

    def test_apply_and_verify_result_strictly_match_prestate(self):
        self.assertEqual(ex._result(encoded(APPLIED),"apply",DERIVE),APPLIED)
        self.assertEqual(ex._result(encoded(APPLIED),"verify-after",DERIVE),APPLIED)
        self.assertEqual(ex._result(encoded(NO_WRITE),"verify-after",DERIVE),NO_WRITE)
        for field,value in (("originSha256","9"*64),("planSha256","9"*64),
                            ("preBasisTx",43),("beforeCurrentDatomsSha256","9"*64),
                            ("afterCurrentDatomsSha256","3"*64),
                            ("afterHistoryDatomsSha256","4"*64),("userData","not allowed")):
            with self.subTest(field=field):
                with self.assertRaises(ValueError):
                    ex._result(encoded({**APPLIED,field:value}),"apply",DERIVE)
        with self.assertRaises(ValueError):
            ex._result(encoded(NO_WRITE),"apply",DERIVE)
        with self.assertRaises(ValueError):
            ex._result(" "*65537,"derive")

    def test_derive_diagnostic_stage_allowlist(self):
        for stage in ex.DERIVE_STAGES:
            with self.assertRaises(ex.DeriveRefused) as caught:
                ex._result(encoded({"status":"UNPROVEN","stage":stage}),"derive")
            self.assertEqual(caught.exception.stage,stage.replace("-","_"))
        for raw in ({"status":"UNPROVEN","stage":"PRIVATE DATA"},
                    {"status":"UNPROVEN","stage":"connection","extra":"PRIVATE DATA"}):
            with self.assertRaises(ValueError) as caught:ex._result(encoded(raw),"derive")
            self.assertNotIn("PRIVATE DATA",str(caught.exception))
        with self.assertRaises(ValueError):ex._result(encoded({"status":"UNPROVEN","stage":"connection"}),"apply",DERIVE)

    def test_probe_static_failure_stage_no_untrusted_message(self):
        def fail(*args):
            args[-1][0]="definition"
            raise RuntimeError("fixture private data")
        with patch.object(ex,"_run_guard_probe",side_effect=fail),self.assertRaises(ex.KernelProbeRefused) as caught:
            ex.run_guard_probe(Path("/fixture"),"fixture",lambda:True)
        self.assertEqual(caught.exception.stage,"definition")
        self.assertEqual(str(caught.exception),"definition")
        self.assertEqual(ex.KernelProbeRefused("PRIVATE DATA").stage,"unknown")

    def test_guard_probe_command_only_disjoint_readonly_fixture(self):
        path=Path("/fixture/"+ex.DATOMIC_VOLUME+"-synthetic")
        cmd=ex._probe_command("odisseu-a6-repair-guard-probe-fixture",path,Path("/fixture/proof"))
        self.assertEqual(cmd[:2],["docker","create"])
        self.assertIn("--cgroupns=host",cmd)
        self.assertIn("--mount=type=bind,src="+str(path)+",dst=/data/datomic-local,readonly",cmd)
        self.assertIn("--mount=type=bind,src=/fixture/proof,dst=/run/odisseu-exclusive/proof,readonly",cmd)
        self.assertEqual(len([x for x in cmd if x.startswith("--mount=")]),2)
        self.assertNotIn("type=volume", " ".join(cmd))
        self.assertNotIn("persistence/client", " ".join(cmd))
        self.assertIn("guard/assert-external!", " ".join(cmd))
        self.assertIn("--network=none",cmd)
        self.assertIn("--cap-drop=ALL",cmd)
        raw=ex._proof_bytes("12345678-1234-1234-1234-123456789abc","a"*64)
        self.assertIn(b":other-writers 0",raw)
        self.assertIn(b":exclusive true",raw)
        self.assertIn(b":container-id \""+b"a"*64+b"\"",raw)

    def test_commands_exact_mount_and_constraints(self):
        name=ex.writer_name("repair-apply-0241-fixture")
        cmd=ex._command(name,Path("/fixture-admin/code"),"apply",expected=DERIVE,cold=True)
        self.assertIn("--mount=type=volume,src="+ex.DATOMIC_VOLUME+
                      ",dst=/data/datomic-local,volume-nocopy",cmd)
        self.assertEqual(len([x for x in cmd if x.startswith("--mount=")]),2)
        self.assertIn("--mount=type=bind,src=/fixture-admin/code,dst=/repair-code,readonly",cmd)
        for flag in ("--network=none","--pull=never","--read-only","--cap-drop=ALL",
                     "--security-opt=no-new-privileges","--user=0:0","--memory=2g",
                     "--memory-swap=2g","--cpus=2.0","--pids-limit=256","--log-driver=none",
                     "--no-healthcheck","--rm"):
            self.assertIn(flag,cmd)
        self.assertEqual(cmd[-6:],["apply"]+[str(EXPECTED[k]) for k in ex.COMMIT_KEYS])
        derive=ex._command(name,Path("/fixture-admin/code"),"derive",
                           copy=Path("/disposable/data"),cold=False)
        self.assertIn("--cpus=1.0",derive)
        self.assertIn("--mount=type=bind,src=/disposable/data,dst=/data/datomic-local",derive)
        self.assertNotIn(ex.DATOMIC_VOLUME," ".join(derive))
        self.assertEqual(derive[-1],"derive")
        after=ex._command(name,Path("/fixture-admin/code"),"verify-after",
                          copy=Path("/disposable/data"),expected=DERIVE,cold=True)
        self.assertEqual(after[-6:],["verify-after"]+[str(EXPECTED[k]) for k in ex.COMMIT_KEYS])
        self.assertNotIn(ex.DATOMIC_VOLUME," ".join(after))
        for invocation in (cmd, derive, after):
            ix = invocation.index("repair-apply")
            self.assertEqual(invocation[ix+1:ix+5],
                             ["-J-Xms64m", "-J-Xmx1280m", "-Srepro", "-Sdeps"])
            self.assertEqual([x for x in invocation if x.startswith("-J-Xm")],
                             ["-J-Xms64m", "-J-Xmx1280m"])
            self.assertIn("--memory=2g", invocation)
            self.assertIn("--memory-swap=2g", invocation)
        with self.assertRaises(ValueError):
            ex._command(name,Path("/code"),"apply",expected=DERIVE,copy=Path("/other"),cold=True)
        with self.assertRaises(ValueError):
            ex._command(name,Path("/code"),"verify-after",expected=DERIVE,copy=Path("/other"))


class Fixtures(unittest.TestCase):
    def setUp(self):
        self.stack=ExitStack()
        self.addCleanup(self.stack.close)
        temp=Path(self.stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.root=temp/"apply"
        self.root.mkdir(mode=0o700)
        self.window="repair-apply-0241-fixture"
        self.dest=self.root/self.window
        self.dest.mkdir(mode=0o700)
        self.old=temp/"old"
        self.old.mkdir(mode=0o700)
        self.old_window=self.old/ex.OLD_WINDOW
        self.old_window.mkdir(mode=0o700)
        self.generation=temp/("a"*64)
        self.generation.mkdir(mode=0o700)
        self.live=temp/"live-source"
        for source in (self.live,self.old_window/"restore-isolated",self.dest/"restore-isolated"):
            source.mkdir(mode=0o700)
            (source/"fixture").write_bytes(b"synthetic fixture")
        self.stack.enter_context(patch.object(ex,"ROOT",self.root))
        self.stack.enter_context(patch.object(ex,"OLD_ROOT",self.old))
        self.stack.enter_context(patch.object(ex,"DATOMIC_SOURCE",str(self.live)))
        self.stack.enter_context(patch.object(ex,"Book",partial(Book,owner=os.geteuid())))
        self.book=ex.Book(self.dest)
        self.root_book=ex.Book(self.root)
        self.intent={"kind":"a6-repair-apply-only-v1","window":self.window,
                     "originSha256":EXPECTED["originSha256"],
                     "baselineSequence":12,"baselineSha256":"8eac0e3e7df8bfd2740476447f96e44590d13b8811b132195b3ab6a656947ef6",
                     "liveContainers":{"node":"a"*64,"jvm":"b"*64},**ex.NO_AUTHORITY}
        self.proof={"kind":"a6-repair-apply-physical-result-v1","window":self.window,
                    "intentSha256":digest(self.intent),"originSha256":EXPECTED["originSha256"],
                    "physicalManifestVerified":True,"sourcePreserved":True,"restoreIsolated":True,
                    **ex.NO_AUTHORITY}
        self.book.seal(ex.INTENT,self.intent)
        self.root_book.seal(ex.SINGLETON,{"window":self.window,"intentSha256":digest(self.intent)})
        self.book.seal(ex.PHYSICAL,self.proof)
        self.plan={"kind":"a6-repair-apply-fresh-plan-v1","window":self.window,
                   "intentSha256":digest(self.intent),"physicalReceiptSha256":digest(self.proof),
                   "originSha256":EXPECTED["originSha256"],"aggregate":DERIVE,
                   **ex.NO_AUTHORITY}
        self.book.seal(ex.FRESH_PLAN,self.plan)
        self.binding={"intentSha256":digest(self.intent),"physicalReceiptSha256":digest(self.proof),
                      "freshPlanReceiptSha256":digest(self.plan),"originSha256":EXPECTED["originSha256"]}
        self.scope=self.stack.enter_context(patch.object(ex,"_scope",return_value=(self.generation,self.root_book,self.book)))
        self.absent=self.stack.enter_context(patch.object(ex,"writer_absent",return_value=True))
        self.cold=self.stack.enter_context(patch.object(ex,"_live_cold"))
        self.image=self.stack.enter_context(patch.object(ex,"_image"))
        self.assets=self.stack.enter_context(patch.object(ex,"_assets",side_effect=lambda gen,code: code.mkdir(mode=0o700)))
        self.stack.enter_context(patch.object(ex,"_verified_assets",return_value={}))
        self.stack.enter_context(patch.object(ex,"_capacity"))
        self.stack.enter_context(patch.object(ex.physical,"_mountinfo",return_value="fixture"))
        self.stack.enter_context(patch.object(ex.physical,"_no_nested_mounts"))
        self.run=self.stack.enter_context(patch.object(ex,"_run"))
        self.stable=lambda *args:True
        self.prewrite=lambda *args:True
        self.stack.enter_context(patch.object(ex,"verify_guard_probe",return_value=True))
        self.staged=self.stack.enter_context(patch.object(ex,"StagedWriter"))

    def test_apply_claim_before_single_start_and_no_repeat(self):
        def observe_launch(cmd,timeout):
            claim=self.book.read(ex.WRITE_STARTED)
            self.assertIsNotNone(claim)
            self.assertEqual(claim["binding"],self.binding)
            self.assertEqual(claim["expected"],DERIVE)
            self.assertEqual(claim["containerName"],ex.writer_name(self.window))
            self.assertTrue(all(claim[k] is False for k in ex.NO_AUTHORITY))
            if cmd[1]=="create":
                self.assertIn("--mount=type=volume,src="+ex.DATOMIC_VOLUME+
                              ",dst=/data/datomic-local,volume-nocopy",cmd)
                self.assertIn("--cgroupns=host",cmd)
                self.assertEqual(timeout,30)
                return SimpleNamespace(returncode=0,stdout="9"*64)
            self.assertEqual(cmd,["docker","start","-a","9"*64])
            self.assertEqual(timeout,240)
            return SimpleNamespace(returncode=0,stdout=encoded(APPLIED))
        self.run.side_effect=observe_launch
        self.assertEqual(ex.apply(self.generation,self.window,DERIVE,self.binding,self.stable,prewrite=self.prewrite),APPLIED)
        self.assertFalse(any(self.dest.glob("executor-work-*")))
        with self.assertRaises(ValueError):
            ex.apply(self.generation,self.window,DERIVE,self.binding,self.stable,prewrite=self.prewrite)
        self.assertEqual(self.run.call_count,2)

    def test_invalid_staged_identity_never_starts(self):
        self.run.return_value=SimpleNamespace(returncode=0,stdout="9"*64)
        self.staged.return_value.validate.side_effect=ValueError("synthetic")
        with self.assertRaises(ValueError):ex.apply(self.generation,self.window,DERIVE,self.binding,self.stable,prewrite=self.prewrite)
        self.assertEqual(self.run.call_count,1)
        self.assertEqual(self.run.call_args.args[0][1],"create")
        self.assertIsNotNone(self.book.read(ex.WRITE_STARTED))
        with self.assertRaises(ValueError):ex.apply(self.generation,self.window,DERIVE,self.binding,self.stable,prewrite=self.prewrite)
        self.assertEqual(self.run.call_count,1)

    def test_apply_static_stages_no_untrusted_messages(self):
        self.run.side_effect=RuntimeError("fixture private data")
        with self.assertRaises(ex.ApplyRefused) as caught:
            ex.apply(self.generation,self.window,DERIVE,self.binding,self.stable,prewrite=self.prewrite)
        self.assertEqual(caught.exception.stage,"create")
        self.assertEqual(str(caught.exception),"create")
        self.assertEqual(ex.ApplyRefused("PRIVATE DATA").stage,"unknown")
        self.assertIsNotNone(self.book.read(ex.WRITE_STARTED))
        self.assertEqual(self.run.call_count,1)
        with self.assertRaises(ValueError):ex.apply(self.generation,self.window,DERIVE,self.binding,self.stable,prewrite=self.prewrite)
        self.assertEqual(self.run.call_count,1)

    def test_start_timeout_static_stage_preserves_uncertain_writer(self):
        def observe_launch(cmd,timeout):
            if cmd[1]=="create":
                return SimpleNamespace(returncode=0,stdout="9"*64)
            self.assertEqual(cmd,["docker","start","-a","9"*64])
            self.absent.return_value=False
            raise TimeoutError("fixture private data")
        self.run.side_effect=observe_launch
        with self.assertRaises(ex.ApplyRefused) as caught:
            ex.apply(self.generation,self.window,DERIVE,self.binding,self.stable,prewrite=self.prewrite)
        self.assertEqual(caught.exception.stage,"start")
        self.assertIsNotNone(self.book.read(ex.WRITE_STARTED))
        self.assertTrue(any(self.dest.glob("executor-write-*")))
        self.assertEqual(self.run.call_count,2)
        with self.assertRaises(ValueError):ex.apply(self.generation,self.window,DERIVE,self.binding,self.stable,prewrite=self.prewrite)
        self.assertEqual(self.run.call_count,2)

    def test_mismatched_binding_refuses_before_claim(self):
        with self.assertRaises(ValueError):
            ex.apply(self.generation,self.window,DERIVE,
                     {**self.binding,"freshPlanReceiptSha256":"9"*64},self.stable,prewrite=self.prewrite)
        self.assertIsNone(self.book.read(ex.WRITE_STARTED))
        self.run.assert_not_called()

    def test_prewrite_checks_before_claim_and_before_launch_not_after_actual_write(self):
        calls=[]
        def prewrite(*args):
            calls.append(True)
            return True
        def writer(cmd,timeout):
            if cmd[1]=="create":
                self.assertEqual(len(calls),3)
                return SimpleNamespace(returncode=0,stdout="9"*64)
            self.assertEqual(len(calls),4)
            return SimpleNamespace(returncode=0,stdout=encoded(APPLIED))
        self.run.side_effect=writer
        ex.apply(self.generation,self.window,DERIVE,self.binding,self.stable,prewrite=prewrite)
        self.assertEqual(len(calls),4)

    def test_changed_preimage_refuses_before_claim(self):
        with self.assertRaises(ValueError):
            ex.apply(self.generation,self.window,DERIVE,self.binding,self.stable,prewrite=lambda:False)
        self.assertIsNone(self.book.read(ex.WRITE_STARTED))
        self.run.assert_not_called()

    def test_changed_preimage_after_claim_never_launches_or_retries(self):
        checks=iter((True,True,False))
        with self.assertRaises(ValueError):
            ex.apply(self.generation,self.window,DERIVE,self.binding,self.stable,prewrite=lambda:next(checks))
        self.assertIsNotNone(self.book.read(ex.WRITE_STARTED))
        self.run.assert_not_called()
        with self.assertRaises(ValueError):
            ex.apply(self.generation,self.window,DERIVE,self.binding,self.stable,prewrite=lambda:True)
        self.run.assert_not_called()

    def test_unproven_claim_consumed(self):
        self.run.side_effect=[SimpleNamespace(returncode=0,stdout="9"*64),SimpleNamespace(returncode=0,stdout=encoded({"status":"UNPROVEN"}))]
        self.assertEqual(ex.apply(self.generation,self.window,DERIVE,self.binding,self.stable,prewrite=self.prewrite),
                         {"status":"UNPROVEN"})
        with self.assertRaises(ValueError):
            ex.apply(self.generation,self.window,DERIVE,self.binding,self.stable,prewrite=self.prewrite)
        self.assertEqual(self.run.call_count,2)

    def test_timeout_and_uncertain_writer_preserve_work_and_no_retry(self):
        def timeout(*args,**kw):
            self.absent.return_value=False
            raise TimeoutError("fixture")
        self.run.side_effect=timeout
        with self.assertRaises(ex.ApplyRefused) as refused:
            ex.apply(self.generation,self.window,DERIVE,self.binding,self.stable,prewrite=self.prewrite)
        self.assertEqual(refused.exception.stage,"create")
        self.assertIsNotNone(self.book.read(ex.WRITE_STARTED))
        self.assertTrue(any(self.dest.glob("executor-write-*")))
        with self.assertRaises(ValueError):
            ex.apply(self.generation,self.window,DERIVE,self.binding,self.stable,prewrite=self.prewrite)
        with self.assertRaises(ValueError):
            ex.verify_after(self.generation,self.window,DERIVE,self.stable)
        self.assertEqual(self.run.call_count,1)
        # Suppose the previously uncertain container is later observed
        # absent. Read-only verify-after is possible, preserves the writer
        # evidence, and does NOT launch another write.
        retained=list(self.dest.glob("executor-write-*"))
        self.absent.return_value=True
        def verify(cmd,timeout):
            self.assertEqual(cmd[-6],"verify-after")
            self.assertNotIn(ex.DATOMIC_VOLUME," ".join(cmd))
            return SimpleNamespace(returncode=0,stdout=encoded(APPLIED))
        self.run.side_effect=verify
        self.assertEqual(ex.verify_after(self.generation,self.window,DERIVE,self.stable),APPLIED)
        self.assertEqual(list(self.dest.glob("executor-write-*")),retained)
        self.assertEqual(self.run.call_count,2)
        with self.assertRaises(ValueError):
            ex.apply(self.generation,self.window,DERIVE,self.binding,self.stable,prewrite=self.prewrite)
        self.assertEqual(self.run.call_count,2)

    def test_derive_old_fresh_and_verify_after_only_disposable_copy(self):
        def observe_copy(cmd,timeout):
            mounts=[x for x in cmd if x.startswith("--mount=")]
            self.assertEqual(len(mounts),2)
            bind=next(x for x in mounts if x.endswith(",dst=/data/datomic-local"))
            copied=Path(bind.split("src=",1)[1].split(",dst=",1)[0])
            self.assertEqual(copied.parent.parent,self.dest)
            self.assertTrue(copied.parent.name.startswith("executor-work-"))
            self.assertEqual((copied/"fixture").read_bytes(),b"synthetic fixture")
            self.assertNotEqual(copied,self.live)
            self.assertNotEqual(copied,self.old_window/"restore-isolated")
            self.assertNotEqual(copied,self.dest/"restore-isolated")
            self.assertNotIn(ex.DATOMIC_VOLUME," ".join(cmd))
            if cmd[-1]=="derive":
                return SimpleNamespace(returncode=0,stdout=encoded(DERIVE))
            self.assertEqual(cmd[-6],"verify-after")
            return SimpleNamespace(returncode=0,stdout=encoded(NO_WRITE))
        self.run.side_effect=observe_copy
        self.assertEqual(ex.derive(self.generation,self.window,"old",self.stable),DERIVE)
        self.assertEqual(ex.derive(self.generation,self.window,"fresh",self.stable,cold=True),DERIVE)
        with self.assertRaises(ValueError):
            ex.derive(self.generation,self.window,str(self.live),self.stable)
        with self.assertRaises(ValueError):
            ex.derive(self.generation,self.window,"fresh",self.stable)
        self.assertIsNone(self.book.read(ex.WRITE_STARTED))
        self.book.seal(ex.WRITE_STARTED,ex._claim(self.generation,self.window,DERIVE,self.binding))
        self.assertEqual(ex.verify_after(self.generation,self.window,DERIVE,self.stable),NO_WRITE)
        self.assertEqual(self.run.call_count,3)
        self.assertFalse(any(self.dest.glob("executor-work-*")))
        self.assertEqual((self.live/"fixture").read_bytes(),b"synthetic fixture")

    def test_verify_after_requires_exact_write_claim(self):
        with self.assertRaises(ValueError):
            ex.verify_after(self.generation,self.window,DERIVE,self.stable)
        self.book.seal(ex.WRITE_STARTED,ex._claim(self.generation,self.window,DERIVE,self.binding))
        with self.assertRaises(ValueError):
            ex.verify_after(self.generation,self.window,{**DERIVE,"preBasisTx":43},self.stable)
        self.run.assert_not_called()


class ColdGate(unittest.TestCase):
    def test_created_writer_config_and_exact_root_proof_mount(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve(strict=True);source=root/"data";source.mkdir()
            code=root/"code";code.mkdir();proof=root/"proof";proof.touch()
            name=ex.writer_name("repair-apply-0241-fixture");cid="a"*64
            command=ex._create_command(name,code,DERIVE,proof)
            doc={"Id":cid,"Name":"/"+name,"Image":ex.IMAGE,"RestartCount":0,
                 "State":{"Status":"created","Running":False,"Pid":0,"Restarting":False,"Dead":False,
                          "OOMKilled":False,"Paused":False,"Error":"","StartedAt":"0001-safe","FinishedAt":"0001-safe"},
                 "HostConfig":{"RestartPolicy":{"Name":"no"},"Privileged":False,"AutoRemove":True,
                               "ReadonlyRootfs":True,"CgroupnsMode":"host","NetworkMode":"none","CapDrop":["ALL"],
                               "SecurityOpt":["no-new-privileges:true"],"Memory":2*2**30,"MemorySwap":2*2**30,
                               "NanoCpus":2_000_000_000,"PidsLimit":256,"LogConfig":{"Type":"none"}},
                 "Config":{"User":"0:0","Entrypoint":["sh"],"Cmd":command[command.index(ex.IMAGE)+1:]},
                 "Mounts":[{"Destination":"/data/datomic-local","Type":"volume","Name":ex.DATOMIC_VOLUME,"Source":str(source),"RW":True},
                           {"Destination":"/repair-code","Type":"bind","Source":str(code),"RW":False},
                           {"Destination":ex.PROOF_TARGET,"Type":"bind","Source":str(proof),"RW":False}]}
            env=["PATH=/fixture/bin"]
            doc["Config"].update(Env=env+[x.removeprefix("--env=") for x in command if x.startswith("--env=")],
                                 WorkingDir="/tmp",Healthcheck={"Test":["NONE"]})
            doc["HostConfig"]["Mounts"]=[{"Type":"volume","Source":ex.DATOMIC_VOLUME,"Target":"/data/datomic-local","VolumeOptions":{"NoCopy":True}},
                                          {"Type":"bind","Source":str(code),"Target":"/repair-code","ReadOnly":True},
                                          {"Type":"bind","Source":str(proof),"Target":ex.PROOF_TARGET,"ReadOnly":True}]
            doc["HostConfig"]["Tmpfs"]={"/tmp":"rw,nosuid,nodev,size=256m,mode=1777",
                                       "/root/.m2/repository/.meta":"rw,nosuid,nodev,noexec,size=4m,mode=0700,uid=0,gid=0"}
            with patch.object(ex,"_run",return_value=SimpleNamespace(returncode=0,stdout=json.dumps([doc]))) as run:
                run.side_effect=lambda cmd: SimpleNamespace(returncode=0,stdout=json.dumps(env)) if cmd[:3]==["docker","image","inspect"] else run.return_value
                self.assertEqual(ex._created_document(cid,name,command,proof,source),doc)
                self.assertEqual(run.call_args_list[0].args[0],["docker","inspect","--type=container",cid])
                self.assertEqual(ex._created_document(cid,name,tuple(command),proof,source),doc)

                # Regression for the actual constructor, not the mock used by
                # apply orchestration: it stores an immutable tuple while
                # Docker JSON always decodes Cmd to a list.
                proof.chmod(0o400)
                book=Book(root,owner=os.geteuid())
                claim={"containerName":name,"fixture":True,**ex.NO_AUTHORITY}
                book.seal(ex.WRITE_STARTED,claim)
                boot="12345678-1234-1234-1234-123456789abc"
                with ExitStack() as stack:
                    stack.enter_context(patch.object(ex,"DATOMIC_SOURCE",str(source)))
                    stack.enter_context(patch.object(ex,"_boot_id",return_value=boot))
                    if os.geteuid()!=0:
                        # Emulate only root DAC access and ownership for this
                        # one existing synthetic proof inode on non-root CI.
                        # All real writes/fsync, Book seals, mode and other
                        # inode checks are exercised without mocking the
                        # constructor or _created_document.
                        actual_open=os.open;actual_fstat=os.fstat
                        proof_identity=(proof.stat().st_dev,proof.stat().st_ino)
                        def root_open(path,flags,*args,**kw):
                            if path==proof and flags & os.O_WRONLY:
                                proof.chmod(0o600)
                                try:return actual_open(path,flags,*args,**kw)
                                finally:proof.chmod(0o400)
                            return actual_open(path,flags,*args,**kw)
                        def root_fstat(fd):
                            st=actual_fstat(fd)
                            if (st.st_dev,st.st_ino)!=proof_identity:return st
                            return SimpleNamespace(st_uid=0,st_mode=st.st_mode,
                                                   st_nlink=st.st_nlink,st_size=st.st_size)
                        stack.enter_context(patch.object(ex.os,"open",side_effect=root_open))
                        stack.enter_context(patch.object(ex.os,"fstat",side_effect=root_fstat))
                    # Moby returns top-level MountPoints as unordered map
                    # projection; successive actual inspect JSON arrays vary.
                    reversed_doc=json.loads(json.dumps(doc))
                    reversed_doc["Mounts"].reverse()
                    inspections=iter((doc,reversed_doc,doc,reversed_doc))
                    def reordered_inspect(cmd):
                        if cmd[:3]==["docker","image","inspect"]:
                            return SimpleNamespace(returncode=0,stdout=json.dumps(env))
                        return SimpleNamespace(returncode=0,stdout=json.dumps([next(inspections)]))
                    run.side_effect=reordered_inspect
                    staged=ex.StagedWriter(book,claim,command,cid,proof)
                    self.assertEqual(staged.command,tuple(command))
                    self.assertEqual(staged.validate(),doc)
                    self.assertEqual(staged.validate(),reversed_doc)
                    run.side_effect=lambda cmd: SimpleNamespace(returncode=0,stdout=json.dumps(env)) if cmd[:3]==["docker","image","inspect"] else run.return_value
                    self.assertEqual(proof.read_bytes(),ex._proof_bytes(boot,cid))
                    self.assertEqual(proof.stat().st_mode & 0o777,0o400)
                    record=book.read(ex.STAGED_RECORD)
                    self.assertEqual(record["containerDefinitionSha256"],ex._inspect_digest(doc))
                    self.assertEqual(ex._inspect_digest(doc),ex._inspect_digest(reversed_doc))
                    self.assertNotEqual(doc,reversed_doc)
                    self.assertEqual(record["writeClaimSha256"],digest(claim))
                    self.assertTrue(all(record[k] is False for k in ex.NO_AUTHORITY))
                    altered=json.loads(json.dumps(doc));altered["Config"]["Cmd"][-1]="different"
                    run.return_value=SimpleNamespace(returncode=0,stdout=json.dumps([altered]))
                    with self.assertRaises(ValueError):staged.validate()
                    # Structural order is the ONLY permitted drift. Changes
                    # even to otherwise-unchecked mount metadata must differ.
                    for mutation in ("key","value","host-order","duplicate","malformed","bool-int"):
                        changed=json.loads(json.dumps(reversed_doc))
                        if mutation=="key":
                            changed["Mounts"][0]["NewKey"]="fixture"
                        elif mutation=="value":
                            changed["Mounts"][0]["Propagation"]="unexpected"
                        elif mutation=="host-order":
                            changed["HostConfig"]["Mounts"].reverse()
                        elif mutation=="duplicate":
                            changed["Mounts"].append(changed["Mounts"][0])
                        elif mutation=="bool-int":
                            changed["State"]["Pid"]=False
                        else:
                            changed["Mounts"].append({"Type":"tmpfs"})
                        run.return_value=SimpleNamespace(returncode=0,stdout=json.dumps([changed]))
                        with self.subTest(mutation=mutation),self.assertRaises(ValueError):
                            staged.validate()
                    run.return_value=SimpleNamespace(returncode=0,stdout=json.dumps([doc]))
                    self.assertEqual(staged.validate(),doc)
                    with self.assertRaises(ex.ApplyRefused) as refused:
                        ex.StagedWriter(book,claim,command,cid,proof)
                    self.assertEqual(refused.exception.stage,"staged_claim")
                    self.assertEqual(book.read(ex.STAGED_RECORD),record)
                for section,field,value in [("HostConfig","CgroupnsMode","private"),("State","Running",True),
                                            ("HostConfig","CapDrop",[]),("HostConfig","Privileged",True),
                                            ("HostConfig","AutoRemove",False),("HostConfig","NetworkMode","host")]:
                    altered=json.loads(json.dumps(doc));altered[section][field]=value
                    run.return_value=SimpleNamespace(returncode=0,stdout=json.dumps([altered]))
                    with self.assertRaises(ValueError):ex._created_document(cid,name,command,proof,source)
                altered=json.loads(json.dumps(doc));altered["Mounts"][-1]["RW"]=True
                run.return_value=SimpleNamespace(returncode=0,stdout=json.dumps([altered]))
                with self.assertRaises(ValueError):ex._created_document(cid,name,command,proof,source)
                altered=json.loads(json.dumps(doc));altered["Mounts"].append({"Destination":"/other","Type":"bind","Source":str(source),"RW":False})
                run.return_value=SimpleNamespace(returncode=0,stdout=json.dumps([altered]))
                with self.assertRaises(ValueError):ex._created_document(cid,name,command,proof,source)
                for field,value in [("Binds",["/data:/other"]),("VolumesFrom",["unknown"]),("Tmpfs",{"/tmp":"rw"})]:
                    altered=json.loads(json.dumps(doc));altered["HostConfig"][field]=value
                    run.return_value=SimpleNamespace(returncode=0,stdout=json.dumps([altered]))
                    with self.assertRaises(ValueError):ex._created_document(cid,name,command,proof,source)
                altered=json.loads(json.dumps(doc));altered["HostConfig"]["Mounts"][0]["VolumeOptions"]["NoCopy"]=False
                run.return_value=SimpleNamespace(returncode=0,stdout=json.dumps([altered]))
                with self.assertRaises(ValueError):ex._created_document(cid,name,command,proof,source)
                altered=json.loads(json.dumps(doc));altered["Config"]["Env"].append("UNEXPECTED=value")
                run.return_value=SimpleNamespace(returncode=0,stdout=json.dumps([altered]))
                with self.assertRaises(ValueError):ex._created_document(cid,name,command,proof,source)
                probe_name="odisseu-a6-repair-guard-probe-fixture"
                probe_cmd=ex._probe_command(probe_name,source,proof)
                probe=json.loads(json.dumps(doc));probe["Name"]="/"+probe_name
                probe["Config"]["Cmd"]=probe_cmd[probe_cmd.index(ex.IMAGE)+1:]
                probe["HostConfig"]["Mounts"]=[{"Type":"bind","Source":str(source),"Target":"/data/datomic-local","ReadOnly":True},
                                                {"Type":"bind","Source":str(proof),"Target":ex.PROOF_TARGET,"ReadOnly":True}]
                probe["Mounts"]=[{"Type":"bind","Source":str(source),"Destination":"/data/datomic-local","RW":False},
                                   {"Type":"bind","Source":str(proof),"Destination":ex.PROOF_TARGET,"RW":False}]
                run.return_value=SimpleNamespace(returncode=0,stdout=json.dumps([probe]))
                observed=ex._created_document(cid,probe_name,probe_cmd,proof,source,probe=True)
                self.assertEqual(observed,probe)
                reordered_probe=json.loads(json.dumps(probe));reordered_probe["Mounts"].reverse()
                run.return_value=SimpleNamespace(returncode=0,stdout=json.dumps([reordered_probe]))
                observed_again=ex._created_document(cid,probe_name,probe_cmd,proof,source,probe=True)
                self.assertNotEqual(observed,observed_again)
                self.assertEqual(ex._inspect_digest(observed),ex._inspect_digest(observed_again))
                reordered_probe["Mounts"][0]["Propagation"]="unexpected"
                run.return_value=SimpleNamespace(returncode=0,stdout=json.dumps([reordered_probe]))
                self.assertNotEqual(ex._inspect_digest(observed),ex._inspect_digest(
                    ex._created_document(cid,probe_name,probe_cmd,proof,source,probe=True)))
                probe["HostConfig"]["Mounts"][0]["ReadOnly"]=False
                run.return_value=SimpleNamespace(returncode=0,stdout=json.dumps([probe]))
                with self.assertRaises(ValueError):ex._created_document(cid,probe_name,probe_cmd,proof,source,probe=True)


    def test_actual_metadata_volume_user_and_intersecting_bind(self):
        fixture = tempfile.TemporaryDirectory()
        self.addCleanup(fixture.cleanup)
        root = Path(fixture.name).resolve(strict=True)
        path = root / "volumes/live/_data"
        path.mkdir(parents=True)
        source = str(path)
        alias = root / "alias"
        alias.symlink_to(path, target_is_directory=True)
        unrelated = root / "unrelated"
        unrelated.mkdir()
        vm={"Id":"b"*64,"Name":"/odisseu-a6-jvm","Image":ex.IMAGE,"Config":{"User":""},
            "Mounts":[{"Name":ex.DATOMIC_VOLUME,"Source":source,"Destination":"/data/datomic-local",
                       "Type":"volume","RW":True}],
            "HostConfig":{"Mounts":[{"Type":"volume","Source":ex.DATOMIC_VOLUME,
                                     "Target":"/data/datomic-local","ReadOnly":False}],
                          "RestartPolicy":{"Name":"no"},"Privileged":False,"AutoRemove":False},
            "State":{"Status":"exited","Running":False,"Pid":0,"Restarting":False,
                     "Dead":False,"OOMKilled":False,"Paused":False,"Error":"","ExitCode":0,
                     "StartedAt":"2026-12-24T20:22:03Z","FinishedAt":"2026-12-24T21:00:00Z"}}
        node={"Id":"a"*64,"Name":"/odisseu-a6-node","State":{"Running":True,"Status":"running"},"Mounts":[]}
        volume={"Name":ex.DATOMIC_VOLUME,"Driver":"local","Scope":"local","Mountpoint":source,"Options":None}
        previous=json.loads(json.dumps(vm))
        previous.update(Id="c"*64,Name="/odisseu-a6-jvm-previous",Image="sha256:"+"d"*64)
        intent={"liveContainers":{"jvm":vm["Id"],"node":node["Id"]},
                "previousJvm":{"containerId":previous["Id"],"imageDigest":previous["Image"],
                               "fingerprint":ex.source_fingerprint(previous)}}
        window="repair-apply-0241-fixture"
        with ExitStack() as stack:
            stack.enter_context(patch.object(ex,"DATOMIC_SOURCE",source))
            stack.enter_context(patch.object(ex,"writer_absent",return_value=True))
            raw=stack.enter_context(patch.object(ex.physical,"_raw_documents",return_value=[vm,node,previous]))
            run=stack.enter_context(patch.object(ex,"_run",return_value=SimpleNamespace(returncode=0,stdout=json.dumps([volume]))))
            stack.enter_context(patch.object(ex.physical,"_mountinfo",return_value="fixture"))
            stack.enter_context(patch.object(ex.physical,"_no_nested_mounts"))
            stack.enter_context(patch.object(ex.physical,"_no_symlinks"))
            handles=stack.enter_context(patch.object(ex,"_no_open_handles"))
            ex._live_cold(window,intent,lambda:True)
            handles.assert_called_once_with(Path(source))
            # Bulk inventory and independently loaded staged definition can
            # differ ONLY by the proven top-level mount array ordering.
            staged=object.__new__(ex.StagedWriter)
            staged.name=ex.writer_name(window);staged.id="f"*64
            own={"Id":staged.id,"Name":"/"+staged.name,
                 "State":{"Running":False,"Status":"created"},
                 "Mounts":[{"Destination":"/repair-code","Type":"bind","Source":str(unrelated),"RW":False},
                           {"Destination":"/data/datomic-local","Type":"volume","Source":source,"RW":True}]}
            reordered=json.loads(json.dumps(own));reordered["Mounts"].reverse()
            with patch.object(staged,"validate",return_value=own):
                raw.return_value=[vm,node,previous,reordered]
                self.assertTrue(ex._live_cold(window,intent,lambda staged=None:True,staged=staged))
                for mutation in ("changed","duplicate","malformed"):
                    changed=json.loads(json.dumps(reordered))
                    if mutation=="changed":
                        changed["Mounts"][0]["RW"]=False
                    elif mutation=="duplicate":
                        changed["Mounts"].append(changed["Mounts"][0])
                    else:
                        changed["Mounts"].append(None)
                    raw.return_value=[vm,node,previous,changed]
                    with self.subTest(mutation=mutation),self.assertRaises(ValueError):
                        ex._live_cold(window,intent,lambda staged=None:True,staged=staged)
            raw.return_value=[vm,node,previous]
            vm["Config"]["User"]="1000:1000"
            with self.assertRaises(ValueError):
                ex._live_cold(window,intent,lambda:True)
            vm["Config"]["User"]="0:0"
            node["Mounts"]=[{"Type":"bind","Source":str(path.parent.parent),"Destination":"/other","RW":False}]
            with self.assertRaises(ValueError):
                ex._live_cold(window,intent,lambda:True)
            node["Mounts"]=[{"Type":"bind","Source":str(unrelated),"Destination":"/other","RW":False}]
            ex._live_cold(window,intent,lambda:True)
            for invalid in (str(alias), str(root / "missing"), str(unrelated) + "/../unrelated"):
                with self.subTest(invalid=invalid):
                    node["Mounts"]=[{"Type":"bind","Source":invalid,"Destination":"/other","RW":False}]
                    with self.assertRaisesRegex(ValueError, "repair_apply_mount_source_refused"):
                        ex._live_cold(window,intent,lambda:True)
            node["Mounts"]=[{"Type":"tmpfs","Source":"","Destination":"/tmp","RW":True}]
            ex._live_cold(window,intent,lambda:True)
            node["Mounts"]=[{"Type":"unknown","Source":"","Destination":"/tmp"}]
            with self.assertRaises(ValueError):
                ex._live_cold(window,intent,lambda:True)
            node["Mounts"]=[]
            unknown={"Name":"/unknown","Id":"e"*64,"State":{"Running":False,"Status":"exited"},
                     "Mounts":[{"Type":"bind","Source":str(alias),"Destination":"/other","RW":True}]}
            raw.return_value=[vm,node,previous,unknown]
            with self.assertRaises(ValueError):
                ex._live_cold(window,intent,lambda:True)
            unknown["Mounts"][0]["Source"]=source
            with self.assertRaises(ValueError):
                ex._live_cold(window,intent,lambda:True)
            unknown["Mounts"][0]["Source"]=str(unrelated)
            ex._live_cold(window,intent,lambda:True)
            # Synthetic replica of the historical exited audit holder. No
            # real production data or Docker calls; pins are derived here.
            audit_root=root / "audit-tmp"
            audit_root.mkdir()
            missing=audit_root / "a6-audit-136.fixture/datomic-work"
            audit=json.loads(json.dumps(previous))
            audit.update(Id="f"*64,Name="/a6-v3-restore-jvm-136")
            audit["Mounts"]=[{"Type":"bind","Source":str(missing),
                               "Destination":"/data/datomic-local","RW":True}]
            raw.return_value=[vm,node,previous,audit]
            with self.assertRaises(ValueError):
                ex._live_cold(window,intent,lambda:True)
            with patch.object(ex,"MISSING_AUDIT_ROOT",audit_root), \
                 patch.object(ex,"MISSING_AUDIT_PATH_SHA256",ex.hashlib.sha256(str(missing).encode()).hexdigest()), \
                 patch.object(ex,"MISSING_AUDIT_WITNESSES",{audit["Id"]:ex.source_fingerprint(audit)}) as pins:
                self.assertTrue(ex._live_cold(window,intent,lambda:True))
                vm["State"].update(Running=True,Status="running")
                self.assertTrue(ex.preflight_live_mounts(window,intent["liveContainers"],intent["previousJvm"],lambda:True))
                vm["State"].update(Running=False,Status="exited")
                audit["HostConfig"]["RestartPolicy"]["Name"]="always"
                with self.assertRaises(ValueError):
                    ex._live_cold(window,intent,lambda:True)
                audit["HostConfig"]["RestartPolicy"]["Name"]="no"
                missing.parent.symlink_to(root / "never-created",target_is_directory=True)
                with self.assertRaises(ValueError):
                    ex._live_cold(window,intent,lambda:True)
                missing.parent.unlink()
                missing.parent.mkdir()
                missing.symlink_to(path,target_is_directory=True)
                with self.assertRaises(ValueError):
                    ex._live_cold(window,intent,lambda:True)
                missing.unlink()
                real_resolve=Path.resolve
                def denied(p,*args,**kwargs):
                    if p==missing:
                        raise PermissionError("fixture: never expose")
                    return real_resolve(p,*args,**kwargs)
                with patch.object(Path,"resolve",denied), self.assertRaisesRegex(ValueError,"repair_apply_mount_source_refused"):
                    ex._live_cold(window,intent,lambda:True)
                with patch.object(ex,"MISSING_AUDIT_WITNESSES",{audit["Id"]:"a"*64}), self.assertRaises(ValueError):
                    ex._live_cold(window,intent,lambda:True)
            raw.return_value=[vm,node,previous,unknown]
            previous["HostConfig"]["RestartPolicy"]["Name"]="always"
            with self.assertRaises(ValueError):
                ex._live_cold(window,intent,lambda:True)
            previous["HostConfig"]["RestartPolicy"]["Name"]="no"
            vm["State"].update(Running=True,Status="running")
            handles.reset_mock()
            self.assertTrue(ex.preflight_live_mounts(window,intent["liveContainers"],intent["previousJvm"],lambda:True))
            handles.assert_not_called()
            unknown["Mounts"][0]["Source"]=str(alias)
            with self.assertRaises(ValueError):
                ex.preflight_live_mounts(window,intent["liveContainers"],intent["previousJvm"],lambda:True)
            raw.return_value=[vm,node,previous]
            vm["State"].update(Running=False,Status="exited")
            volume["Mountpoint"]="/other"
            run.return_value=SimpleNamespace(returncode=0,stdout=json.dumps([volume]))
            with self.assertRaises(ValueError):
                ex._live_cold(window,intent,lambda:True)

    def test_writer_absence_broad_prefix(self):
        with patch.object(ex,"_run",return_value=SimpleNamespace(returncode=0,stdout="")) as run:
            self.assertTrue(ex.writer_absent("repair-apply-0241-fixture"))
            self.assertEqual(run.call_args.args[0],["docker","ps","-a","--format","{{.Names}}"])
            run.return_value=SimpleNamespace(returncode=0,stdout="unrelated-healthy\n")
            self.assertTrue(ex.writer_absent("repair-apply-0241-fixture"))
            run.return_value=SimpleNamespace(returncode=0,stdout="odisseu-a6-repair-apply-unknown\n")
            self.assertFalse(ex.writer_absent("repair-apply-0241-fixture"))


if __name__ == "__main__":
    unittest.main()
