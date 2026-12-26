"""All fixtures synthetic; no actual Docker commands, root path, or DB access."""
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from contextlib import ExitStack
import tempfile
import unittest
from unittest.mock import patch

import a6_rehearsal_aggregate_host as r

OK = {"status":"aggregate-only","basis":10,"startT":7,"endT":10,"transactions":4,
      "nativeDatoms":17,"projectedHistoryCount":17,"duplicateControls":0,"canonicalBytes":10629,
      "pages":1,"independentPages":1,"bootstrapBasis":6,"bootstrapMatches":True,
      "commitment":"a"*64,"bootstrapCommitment":"b"*64,
      "types":{"db.type/instant":4,"db.type/keyword":2,"db.type/ref":8,"db.type/string":3},
      "opaque":{"unclassifiedString":2,"structured":1},
      "indexes":{"current":{"count":13,"commitment":"c"*64,"pages":4,"independentPages":4},
                 "history":{"count":17,"commitment":"d"*64,"pages":4,"independentPages":4},"historyCountMatches":True},
      "sourceIdentityVerified":False,"indexEquivalenceVerified":False,"opaqueSemanticsVerified":False,
      "exportAuthority":False,"releaseAuthority":False}
REFUSED = {"status":"refused","reason":"bootstrap-mismatch","exportAuthority":False,"releaseAuthority":False}

class BookFixture:
    data={}
    def __init__(self,*args,**kwargs):pass
    def read(self,key): return self.data.get(key)
    def seal(self,key,value):
        if key in self.data:raise ValueError("exists")
        self.data[key]=value

class TestAggregate(unittest.TestCase):
    def test_exact_assets_and_wire(self):
        for name, sha in r.CODE.items():
            self.assertEqual(hashlib.sha256((Path(r.__file__).parent/name).read_bytes()).hexdigest(), sha)
        self.assertEqual(r._read_aggregate("startup ignored\n"+json.dumps(OK)),OK)
        self.assertEqual(r._read_aggregate(json.dumps(REFUSED)),REFUSED)
        for bad in ({**OK,"extra":"raw private value"},{**OK,"startT":11},{**OK,"exportAuthority":True},
                    {**OK,"sourceIdentityVerified":True},{**OK,"duplicateControls":2},
                    {**OK,"types":{"private":17}},{**OK,"opaque":{"structured":4}},
                    {**OK,"indexes":{**OK["indexes"],"history":{**OK["indexes"]["history"],"count":18}}},
                    {**OK,"canonicalBytes":True},{**REFUSED,"reason":"private"},
                    {**REFUSED,"row":"secret"}, {"status":"passed"}):
            with self.assertRaises(ValueError): r._read_aggregate(json.dumps(bad))
        with self.assertRaises(ValueError): r._read_aggregate('{"status":"refused","status":"aggregate-only"}')
        with self.assertRaises(ValueError): r._read_aggregate("x"*65537)

    @staticmethod
    def doc():
        return {"sequence":14,"baselineSha256":r.SEAL,"state":{"botVersion":"0.24.0","provenance":{"checkpointSha256":r.CHECKPOINT}},
                r.baseline.REPAIR_APPLY_ABORTED_FIELD:{"repairWindow":r.WINDOW,"evidence":{**r.PINS,**r.physical.AUTHORITY}}}

    def test_refuse_wrong_front_gate_before_physical(self):
        for modify in (lambda d:d.update(sequence=13),lambda d:d.update(baselineSha256="x"*64),
                       lambda d:d["state"]["provenance"].update(checkpointSha256="x"*64),
                       lambda d:d[r.baseline.REPAIR_APPLY_ABORTED_FIELD].update(repairWindow="other"),
                       lambda d:d[r.baseline.REPAIR_APPLY_ABORTED_FIELD]["evidence"].update(noWriteVerified=False),
                       lambda d:d[r.baseline.REPAIR_APPLY_ABORTED_FIELD]["evidence"].update(physicalReceiptSha256="x"*64),
                       lambda d:d[r.baseline.REPAIR_APPLY_ABORTED_FIELD]["evidence"].update(releaseAuthority=True)):
            d=self.doc(); modify(d)
            with patch.object(r.baseline,"_private_root_file",return_value=b"synthetic"), \
                 patch.object(r.baseline,"_checked_seal",return_value=d), \
                 patch.object(r.baseline,"verify_active_baseline") as verify:
                with self.assertRaises(ValueError):r._observe(lambda:True)
                verify.assert_not_called()

    def test_observe_exact_physical_and_runtime(self):
        d=self.doc(); checked={"verified":True,"sequence":14,"baselineSha256":r.SEAL,"botVersion":"0.24.0","currentJvm":r.IMAGE,
                 "state":{"hold":"true","recoveryPending":False},r.baseline.REPAIR_APPLY_ABORTED_FIELD:d[r.baseline.REPAIR_APPLY_ABORTED_FIELD],
                 **r.physical.AUTHORITY}
        intent={"checkpointSha256":r.CHECKPOINT}
        started={"journal":{"synthetic":1},"exit":{"synthetic":2}}
        actual={"physicalManifestVerified":True,"restoreIsolated":True,"sourcePreserved":True,**r.physical.AUTHORITY}
        source=r._fixed_source()
        orig=r.digest
        def dg(v):
            return r.PINS["intentSha256"] if v is intent else r.PHYSICAL if v is actual else orig(v)
        plan={"jvmDigest":r.IMAGE,"system":"odisseu-m90-core","database":"core"}
        def read(name):
            return {r.physical.INTENT:intent,r.physical.STARTED:started}[name]
        with patch.object(r.baseline,"_private_root_file",return_value=b"synthetic"), \
             patch.object(r.baseline,"_checked_seal",return_value=d), \
             patch.object(r.baseline,"verify_active_baseline",return_value=checked), \
             patch.object(r.baseline,"_historical_success_root_binding",return_value=(plan,{},{})), \
             patch.object(r,"_source_path",return_value=source),patch.object(r,"Book") as book, \
             patch.object(r,"digest",side_effect=dg),patch.object(r.physical,"verify_physical_receipt",return_value=actual) as verify:
            book.return_value.read.side_effect=read
            self.assertEqual(r._observe(lambda:True),(r.SEAL,r.PHYSICAL,source))
            self.assertEqual(verify.call_args.args[0],source.parent)
            verify.return_value={**actual,"sourcePreserved":False}
            with self.assertRaises(ValueError):r._observe(lambda:True)
            verify.return_value=actual
            checked["state"]["hold"]="false"
            with self.assertRaises(ValueError):r._observe(lambda:True)

    def test_exact_source_no_live_alias_or_override(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td).resolve(); live=root/"live"; live.mkdir()
            source=root/r.WINDOW/"restore-isolated";source.mkdir(parents=True);(source.parent/"data").mkdir()
            alias=root/"alias";alias.symlink_to(source,target_is_directory=True)
            with patch.object(r.physical,"REPAIR_ROOT",root),patch.object(r,"DATOMIC_SOURCE",live):
                self.assertEqual(r._source_path(source),source)
                for bad in (live,root,source.parent,alias):
                    with self.assertRaises(ValueError):r._source_path(bad)
                with patch.object(r,"DATOMIC_SOURCE",root):
                    with self.assertRaises(ValueError):r._source_path(source)
                for path in (root,source.parent,source,source.parent/"data"):
                    raw = f"21 20 0:1 / {path} rw - ext4 fixture rw\n".replace("\\n","\n")
                    with patch.object(r.retained_tree,"_mountinfo",return_value=raw):
                        with self.assertRaises(ValueError):r._source_path(source)

    def test_retained_mount_overlap_refuses_alias_and_ancestor(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td).resolve(); source=root/r.WINDOW/"restore-isolated";source.mkdir(parents=True);(source.parent/"data").mkdir();live=root/"live";live.mkdir()
            alias=root/"alias";alias.symlink_to(source,target_is_directory=True)
            def run(args):
                return SimpleNamespace(returncode=0,stdout="a"*64 if "ps" in args else json.dumps([mount]))
            with patch.object(r.physical,"REPAIR_ROOT",root),patch.object(r,"DATOMIC_SOURCE",live),patch.object(r,"_run",side_effect=run),patch("a6_root_backup._no_open_handles") as handles:
                for ptr in (source,alias,root,source/"child",source.parent/"data"):
                    mount={"Type":"bind","Source":str(ptr)}
                    with self.assertRaises(ValueError):r._retained_unmounted(source)
                handles.assert_not_called()
                mount={"Type":"bind","Source":str(live)}
                r._retained_unmounted(source);self.assertEqual([c.args[0] for c in handles.call_args_list],[source,source.parent/"data"])

    def test_command_never_mounts_retained_or_live_and_preserves_work(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td).resolve(); source=root/r.WINDOW/"restore-isolated";source.mkdir(parents=True);(source.parent/"data").mkdir(); live=root/"live";live.mkdir()
            cmds=[]
            def run(args,timeout=30):
                cmds.append(args)
                return SimpleNamespace(returncode=0,stdout=r.IMAGE if "inspect" in args else json.dumps(OK))
            with patch.object(r.physical,"REPAIR_ROOT",root),patch.object(r,"DATOMIC_SOURCE",live), \
                 patch.object(r,"_context"),patch.object(r,"_no_prior_work"),patch.object(r,"_retained_unmounted"), \
                 patch.object(r.physical,"_tree",return_value={"file":"hash"}),patch.object(r.physical,"_copy",side_effect=lambda s,d,t:d.mkdir()), \
                 patch.object(r,"_capacity"),patch.object(r,"_assets",return_value={"fixture.clj":b"fixture"}), \
                 patch.object(r,"_names_absent",return_value=True),patch.object(r,"_run",side_effect=run):
                self.assertEqual(r._run_copy(root,source,lambda:True),OK)
            cmd=cmds[-1]
            self.assertIn("run",cmd)
            for option in ["--network=none","--read-only","--pull=never","--memory=2g","--memory-swap=2g",
                           "--cpus=1.0","--log-driver=none","--tmpfs=/data/datomic-local:rw,nosuid,nodev,noexec,size=1m,mode=0000",r.IMAGE]:
                self.assertIn(option,cmd)
            self.assertNotIn(str(source),str(cmd));self.assertNotIn(str(live),str(cmd))
            work=list(root.glob(r.WORK_PREFIX+"*"));self.assertEqual(len(work),1)
            self.assertIn("src="+str(work[0]/"data")+",dst=/audit-storage",str(cmd))

    def test_one_shot_preflight_and_read_only_retrieval(self):
        BookFixture.data={}
        with tempfile.TemporaryDirectory() as td:
            root=Path(td).resolve();source=root/r.WINDOW/"restore-isolated";source.mkdir(parents=True)
            with patch.object(r,"_observe",return_value=(r.SEAL,r.PHYSICAL,source)),patch.object(r,"_context"), \
                 patch.object(r,"Book",BookFixture),patch.object(r,"_assets",return_value={}),patch.object(r,"_no_prior_work"), \
                 patch.object(r,"_retained_unmounted"),patch.object(r.physical,"_tree",return_value={"file":"hash"}), \
                 patch.object(r,"_capacity_report",return_value={"sourceBytes":1}),patch.object(r,"_run_copy",return_value=OK) as run,patch.object(r,"_names_absent",return_value=True):
                generation=root/("a"*64)
                pre=r._one_shot(generation,lambda:True,preflight=True)
                self.assertTrue(pre["noClaimCreated"]); self.assertEqual(pre["capacity"]["sourceBytes"],1); self.assertEqual(BookFixture.data,{})
                receipt=r._one_shot(generation,lambda:True,preflight=False)
                self.assertEqual(receipt["aggregate"],OK);self.assertFalse(receipt["exportAuthority"])
                self.assertEqual(r._one_shot(generation,lambda:True,preflight=False),receipt);run.assert_called_once()
                del BookFixture.data[r.RESULT]
                with self.assertRaises(ValueError):r._one_shot(generation,lambda:True,preflight=False)
                run.assert_called_once()

    def test_preflight_capacity_is_only_aggregate_and_low_resource_refuses(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td).resolve(); source=root/"fake-source";source.mkdir()
            (source/"synthetic.txt").write_bytes(b"synthetic")
            with patch.object(r,"_capacity"),patch.object(r.shutil,"disk_usage",return_value=SimpleNamespace(free=2*(1<<30))),patch.object(r.Path,"read_text",return_value="MemAvailable: 4194304 kB\n"):
                v=r._capacity_report(root,source)
                self.assertEqual(v["sourceBytes"],9)
                self.assertEqual(v["requiredFreeBytes"],(1<<30)+9)
                self.assertEqual(v["memAvailableBytes"],4*(1<<30))
                self.assertNotIn("synthetic.txt",json.dumps(v))
            with patch.object(r,"_capacity"),patch.object(r.shutil,"disk_usage",return_value=SimpleNamespace(free=9)),patch.object(r.Path,"read_text",return_value="MemAvailable: 4194304 kB\n"):
                with self.assertRaises(ValueError):r._capacity_report(root,source)

    def test_wrong_authorization_never_opens_host(self):
        with patch.object(r.os,"geteuid",return_value=0),patch.object(r.os,"uname",return_value=SimpleNamespace(nodename=r.VM["hostname"])):
            for window,auth in (("other",r.AUTH),(r.WINDOW,"bad"),(r.WINDOW,r.PREFLIGHT_AUTH)):
                with self.assertRaises(ValueError):r.main(window,auth)

if __name__=="__main__":unittest.main()
