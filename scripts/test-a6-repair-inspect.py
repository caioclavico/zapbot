"""Synthetic path/guard/command tests. Never run Docker or a live adapter."""
from pathlib import Path
import hashlib
import json
import os
from functools import partial
from contextlib import ExitStack
from a6_rollback_replacement import Book
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import a6_repair_inspect as r

OK={"status":"MIRROR_ONLY_CANDIDATE","blocked":1,"reason":"partial-v3-progress","planSha256":"a"*64}

class InspectionTests(unittest.TestCase):
    def test_reviewed_assets(self):
        for n,sha in r.CODE.items():
            self.assertEqual(hashlib.sha256((Path(r.__file__).parent/n).read_bytes()).hexdigest(),sha)
        default=Path(r.__file__).parent.parent/"modules/pokemon/infrastructure/pokemon/infrastructure/datomic/xp_reconciliation.clj"
        self.assertNotEqual(hashlib.sha256(default.read_bytes()).hexdigest(),r.CODE["a6_repair_xp_reconciliation.clj"])
        inspected=(Path(r.__file__).parent/"a6_repair_xp_reconciliation.clj").read_text()
        self.assertNotIn("(defn reconcile!",inspected)
        self.assertNotIn("(d/transact",inspected)
        self.assertNotIn("(d/create-database",inspected)

    def test_output_only_static(self):
        self.assertEqual(r._read_commitment(json.dumps(OK)),OK)
        self.assertEqual(r._read_commitment('{"status":"UNPROVEN"}'),{"status":"UNPROVEN"})
        with self.assertRaises(ValueError):r._read_commitment('{"status":"PASS","status":"UNPROVEN"}')
        for bad in ({**OK,"pokemonId":"private"}, {**OK,"blocked":True}, {**OK,"blocked":2},
                    {**OK,"reason":"other"},{**OK,"planSha256":"x"}, {"status":"PASS"},
                    {"status":"UNPROVEN","detail":"private"}):
            with self.assertRaises(ValueError): r._read_commitment(json.dumps(bad))

    def test_copy_isolated_and_no_runtime_commands(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td).resolve();source=root/"retained";source.mkdir()
            cmds=[]
            def run(cmd,timeout=30):
                cmds.append(cmd)
                return SimpleNamespace(returncode=0,stdout=r.IMAGE if cmd[1:3]==["image","inspect"] else "" if cmd[1]=="ps" else json.dumps(OK))
            with patch.object(r,"Book"),patch.object(r.physical,"_tree",return_value={"one":"abc"}), \
                 patch.object(r.physical,"_copy") as copied,patch.object(r,"_assets"),patch.object(r,"_capacity"), \
                 patch.object(r,"_run",side_effect=run),patch.object(r,"_absent",return_value=True), \
                 patch.object(r.physical,"_mountinfo",return_value="synthetic"),patch.object(r.physical,"_no_nested_mounts"):
                self.assertEqual(r._inspect_copy(root,root,source,lambda:True),OK)
            self.assertEqual(len(cmds),3)
            cmd=cmds[-1]
            self.assertEqual(cmd[:2],["docker","run"])
            self.assertTrue(all(x in cmd for x in ["--rm","--pull=never","--network=none","--read-only",
                "--cap-drop=ALL","--security-opt=no-new-privileges","--memory=2g","--memory-swap=2g","--cpus=1.0","--pids-limit=256","--log-driver=none",r.IMAGE]))
            self.assertNotIn(str(source),str(cmd))
            self.assertNotIn("/var/lib/docker/volumes",str(cmd))
            self.assertEqual(copied.call_args.args[0],source)
            self.assertTrue(copied.call_args.args[1].parent.name.startswith("inspect-"))
            self.assertEqual(list(root.iterdir()),[source])

    def test_timeout_preserves_uncertain_bind(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td).resolve();source=root/"retained";source.mkdir()
            with patch.object(r,"Book"),patch.object(r.physical,"_tree",return_value={"one":"abc"}), \
                 patch.object(r.physical,"_copy"),patch.object(r,"_assets"),patch.object(r,"_capacity"), \
                 patch.object(r,"_run",side_effect=[SimpleNamespace(returncode=0,stdout=""),SimpleNamespace(returncode=0,stdout=r.IMAGE),TimeoutError()]), \
                 patch.object(r,"_absent",side_effect=[True,False]),patch.object(r.shutil,"rmtree") as remove:
                with self.assertRaises(TimeoutError):r._inspect_copy(root,root,source,lambda:True)
            remove.assert_not_called()
            self.assertEqual(len(list(root.glob("inspect-*"))),1)

    def test_guard_blocks_before_copy(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td).resolve();source=root/"retained";source.mkdir()
            with patch.object(r,"Book"),patch.object(r.physical,"_tree",return_value={"one":"abc"}), \
                 patch.object(r,"_capacity"),patch.object(r,"_run",return_value=SimpleNamespace(returncode=0,stdout="")),patch.object(r.physical,"_copy") as copy:
                with self.assertRaises(ValueError):r._inspect_copy(root,root,source,lambda:False)
            copy.assert_not_called()

    def test_no_physical_proof_blocks_before_live_verify(self):
        doc={"sequence":12,"state":{"botVersion":"0.24.0"},
             r.baseline.REPAIR_REOPEN_FIELD:{"repairWindow":"repair-0241-test","evidence":{"physicalBackupVerified":False}}}
        with patch.object(r.baseline,"_private_root_file",return_value=b"fixture"), \
             patch.object(r.baseline,"_checked_seal",return_value=doc), \
             patch.object(r.baseline,"verify_active_baseline") as verify:
            with self.assertRaises(ValueError):r._observe("repair-0241-test",lambda:True)
            verify.assert_not_called()

    def test_exact_physical_receipt_and_root_plan(self):
        from a6_snapshot_backup import digest
        receipt={"physicalManifestVerified":True,"restoreIsolated":True,"sourcePreserved":True,**r.backup.NO_AUTHORITY}
        evidence={"physicalBackupVerified":True,"jvmShutdown":True,"physicalReceiptSha256":digest(receipt),**r.backup.NO_AUTHORITY}
        doc={"sequence":12,"baselineSha256":"b"*64,"state":{"botVersion":"0.24.0"},
             r.baseline.REPAIR_REOPEN_FIELD:{"repairWindow":"repair-0241-test","evidence":evidence}}
        prior={"state":{"provenance":{}}}
        checked={"verified":True,"baselineSha256":"b"*64,"currentJvm":r.IMAGE,"state":{"hold":"true"}}
        plan={"jvmDigest":r.IMAGE,"system":"odisseu-m90-core","database":"core"}
        with patch.object(r.baseline,"_private_root_file",return_value=b"fixture"), \
             patch.object(r.baseline,"_checked_seal",return_value=doc), \
             patch.object(r.baseline,"verify_active_baseline",return_value=checked), \
             patch.object(r.baseline,"_repair_predecessor",return_value=(prior,b"prior")), \
             patch.object(r.baseline,"_historical_success_root_binding",return_value=(plan,{},{})), \
             patch.object(r,"Book") as book,patch.object(r.physical,"verify_physical_receipt",return_value=receipt):
            book.return_value.read.side_effect=[{"kind":"intent"},{"journal":{},"exit":{}}]*2
            self.assertEqual(r._observe("repair-0241-test",lambda:True),("b"*64,digest(receipt),r.backup.ROOT/"repair-0241-test"/"restore-isolated"))
            evidence["physicalReceiptSha256"]="c"*64
            with self.assertRaises(ValueError):r._observe("repair-0241-test",lambda:True)
    def test_prior_uncertain_blocks_before_copy(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td).resolve()
            (root/"inspect-leftover").mkdir()
            with patch.object(r,"Book"),patch.object(r,"_run",return_value=SimpleNamespace(returncode=0,stdout="")), \
                 patch.object(r.physical,"_tree") as tree:
                with self.assertRaises(ValueError):r._inspect_copy(root,root,root/"source",lambda:True)
            tree.assert_not_called()

    def test_bounded_stdout(self):
        import sys
        self.assertEqual(r._run([sys.executable,"-c","print('ok')"]).stdout,"ok\n")
        with self.assertRaises(ValueError):
            r._run([sys.executable,"-c","print('x'*70000)"])

    def test_nonroot_blocks_before_host(self):
        with patch.object(r.os,"geteuid",return_value=1000),patch.object(r.os,"uname") as uname:
            with self.assertRaises(ValueError):r.main("repair-0241-test",r.AUTH)
            uname.assert_not_called()

class OneShotTests(unittest.TestCase):
    def setUp(self):
        self.stack=ExitStack();self.addCleanup(self.stack.close)
        self.root=Path(self.stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.window="repair-0241-test";self.dest=self.root/self.window
        self.dest.mkdir(mode=0o700)
        self.generation=self.root/("e"*64)
        self.before=("b"*64,"c"*64,self.dest/"restore-isolated")
        self.stable=True
        self.stack.enter_context(patch.object(r.backup,"ROOT",self.root))
        self.stack.enter_context(patch.object(r,"Book",partial(Book,owner=os.geteuid())))
        self.observe=self.stack.enter_context(patch.object(r,"_observe",return_value=self.before))
        self.assets=self.stack.enter_context(patch.object(r,"_verified_assets",return_value={}))
        self.inspect=self.stack.enter_context(patch.object(r,"_inspect_copy",return_value=OK))
        self.capacity=self.stack.enter_context(patch.object(r,"_capacity"))
        self.book=Book(self.dest,owner=os.geteuid())
    def invoke(self):
        return r._one_shot(self.window,self.generation,lambda:self.stable)
    def test_completion_and_readonly_replay(self):
        self.assertEqual(self.invoke(),OK)
        self.inspect.assert_called_once()
        claim=self.book.read(r.CLAIM);receipt=self.book.read(r.RESULT)
        self.assertEqual(receipt["aggregate"],OK)
        self.assertTrue(all(claim[k] is False and receipt[k] is False for k in r.backup.NO_AUTHORITY))
        self.assertEqual(receipt["baselineSha256"],"b"*64)
        self.assertEqual(receipt["physicalReceiptSha256"],"c"*64)
        self.assertEqual(receipt["codeSha256"],r.CODE)
        self.assertEqual(receipt["imageDigest"],r.IMAGE)
        self.assertEqual(receipt["adminBundleSha256"],"e"*64)
        self.assertNotIn(str(self.root),json.dumps(receipt))
        initial=(self.dest/r.RESULT).read_bytes()
        self.capacity.side_effect=ValueError("synthetic insufficient memory now")
        self.assertEqual(self.invoke(),OK)
        self.inspect.assert_called_once()
        self.capacity.assert_called_once()
        self.assertEqual(initial,(self.dest/r.RESULT).read_bytes())
        self.assertEqual(os.stat(self.dest/r.RESULT).st_mode&0o777,0o600)
    def test_insufficient_capacity_before_claim(self):
        self.capacity.side_effect=ValueError("synthetic insufficient capacity")
        with self.assertRaises(ValueError):self.invoke()
        self.assertIsNone(self.book.read(r.CLAIM))
        self.assertIsNone(self.book.read(r.RESULT))
        self.inspect.assert_not_called()

    def test_claim_precedes_inspection_and_partial_blocks(self):
        def fail(*_):
            self.assertIsNotNone(self.book.read(r.CLAIM))
            self.assertIsNone(self.book.read(r.RESULT))
            raise TimeoutError("synthetic")
        self.inspect.side_effect=fail
        with self.assertRaises(TimeoutError):self.invoke()
        with self.assertRaises(ValueError):self.invoke()
        self.inspect.assert_called_once()
    def test_guard_flip_never_writes_result(self):
        def flip(*_):
            self.stable=False
            return OK
        self.inspect.side_effect=flip
        with self.assertRaises(ValueError):self.invoke()
        self.assertIsNotNone(self.book.read(r.CLAIM))
        self.assertIsNone(self.book.read(r.RESULT))
        self.stable=True
        with self.assertRaises(ValueError):self.invoke()
        self.inspect.assert_called_once()
    def test_proof_or_code_drift_refuses_replay(self):
        self.invoke()
        self.observe.return_value=("d"*64,"c"*64,self.before[2])
        with self.assertRaises(ValueError):self.invoke()
        self.observe.return_value=self.before
        self.assets.side_effect=ValueError("synthetic")
        with self.assertRaises(ValueError):self.invoke()
        self.inspect.assert_called_once()
    def test_untrusted_book_refuses(self):
        self.dest.chmod(0o755)
        with self.assertRaises(ValueError):self.invoke()
        self.inspect.assert_not_called()
    def test_tampered_result_refuses_replay(self):
        self.invoke()
        receipt=self.book.read(r.RESULT)
        (self.dest/r.RESULT).unlink() # synthetic corruption only
        self.book.seal(r.RESULT,{**receipt,"releaseAuthority":0})
        with self.assertRaises(ValueError):self.invoke()
        self.inspect.assert_called_once()
    def test_unproven_is_also_consumed(self):
        self.inspect.return_value={"status":"UNPROVEN"}
        self.assertEqual(self.invoke(),{"status":"UNPROVEN"})
        self.assertEqual(self.invoke(),{"status":"UNPROVEN"})
        self.inspect.assert_called_once()

if __name__=="__main__":unittest.main()
