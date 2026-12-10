import copy
from contextlib import contextmanager
import runpy
from pathlib import Path
import unittest

import a6_node_only_executor as runner
from a6_node_only_docker import replacement_config
import a6_node_operational_registry as registry
from a6_post_v3_backup import digest


class NodeOnlyExecutor(unittest.TestCase):
    def setUp(self):
        self.old = runpy.run_path(str(Path(__file__).with_name("test-a6-node-operational-registry.py")))["NodeOperationalRegistration"]()
        self.old.setUp()
        self.origin = self.old.orig
        self.evidence = {**self.old.art, "overlayRevision":runner.OVERLAY,
                         "archiveSha256":runner.ZIP_SHA256, "imageId":runner.BUILD, "changes":runner.CHANGES}
        self.called = False

    def official(self, before, held):
        return {"state":"baseline-verified","scope":"preparation-only","deployStarted":False,"blocked":[],
                "rollback_preserved":{s:{"container":before[k]["id"],"image":before[k]["image"]}
                    for s,k in (("node","rollbackNode"),("jvm","rollbackJvm"))}}

    def backup(self, window):
        plan={"windowId":window,"imageSha":self.origin["jvm"]["revision"],
              **{s+"Digest":self.origin[s]["image"] for s in ("node","jvm","rollbackNode","rollbackJvm")}}
        return {"operation":"post-v3-preflight","capacity":{"sufficient":True},"plan":plan,"planSha256":digest(plan)}

    @contextmanager
    def locked(self):
        yield lambda:True

    def operator(self, origin, evidence):
        auth=registry.authorization_fields(before=origin,artifact=evidence,transaction="a"*48,
                                           issued_at=100,expires_at=200)
        return auth,b"h"*64,lambda raw,sig: raw==registry._bytes(auth) and sig==b"h"*64

    def model(self, origin, evidence):
        self.called=True
        origin["node"].update(id="9"*64, image=evidence["imageId"], revision=evidence["overlayRevision"],
                              mounts=origin["node"]["mounts"]+list(registry.SCOPE_MOUNTS))
        return origin

    def run_trial(self, **kw):
        args=dict(read=lambda:copy.deepcopy(self.origin),official=self.official,backup=self.backup,
          images=lambda:True,verify_artifact=lambda:self.evidence,model=self.model,
          operator_fixture=self.operator,clock=lambda:150,lock=self.locked,holders=lambda:True)
        return runner.rehearse(**{**args,**kw})

    def test_passes_without_mutating_origin_and_report_cannot_authorize(self):
        before=copy.deepcopy(self.origin)
        report=self.run_trial()
        self.assertEqual(report["nodeImageSha"],runner.OVERLAY)
        self.assertEqual(report["jvmImageSha"],before["jvm"]["revision"])
        self.assertFalse(report["acceptedForDeploy"])
        self.assertFalse(report["productionChanged"])
        self.assertEqual(before,self.origin)
        with self.assertRaisesRegex(ValueError,"authorization-mismatch"):
            self.run_trial(operator_fixture=lambda *_:(report,b"h"*64,lambda *_:True))

    def test_fail_closed_before_model_with_no_preflight_wrong_candidate_or_backup(self):
        for kw in ({"official":lambda *_:None}, {"images":lambda:False}, {"backup":lambda *_:None},
                   {"verify_artifact":lambda:{**self.evidence,"imageId":"sha256:"+"5"*64}}):
            with self.subTest(kw=list(kw)),self.assertRaises(ValueError):
                self.run_trial(**kw)
            self.assertFalse(self.called)

    def test_drift_is_rejected(self):
        for field,key,value in (("jvm","image","sha256:"+"a"*64),
              ("node","image","sha256:"+"a"*64),("datomic","observationHash","c"*63+"e"),
              ("rollbackNode","id","a"*64),("rollbackJvm","id","b"*64)):
            def bad(origin,evidence):
                trial=self.model(origin,evidence)
                trial[field][key]=value
                return trial
            with self.subTest(field=field),self.assertRaises(ValueError):
                self.run_trial(model=bad)
        with self.assertRaisesRegex(ValueError,"postcheck-datomic-holder-drift"):
            self.run_trial(holders=lambda:False)

    def test_docker_plan_only_adds_private_scope_configuration(self):
        mount={"Type":"bind","Source":"/source","Destination":"/data","Mode":"rw","RW":True,"Propagation":"rprivate"}
        old={"Id":self.origin["node"]["id"],"Config":{"User":"1000:1000","Env":["VAR=x"]},
             "HostConfig":{"AutoRemove":False,"NetworkMode":"host","Binds":["/source:/data:rw"]},"Mounts":[mount]}
        image={"Id":runner.BUILD,"Config":{"User":"1000:1000","Labels":{
             "org.opencontainers.image.revision":runner.OVERLAY,"io.odisseu.artifact.scope":"node-preparation-only",
             "io.odisseu.node.base-revision":self.origin["node"]["revision"]}}}}
        cfg,mounts=replacement_config(old,image,self.origin)
        self.assertEqual(cfg["Image"],runner.BUILD)
        self.assertEqual(cfg["Env"][0],"VAR=x")
        self.assertEqual(mounts,{m["Destination"]:m for m in [mount,*registry.SCOPE_MOUNTS]})
        self.assertIn("/source:/data:rw",cfg["HostConfig"]["Binds"])
        self.assertFalse(cfg["HostConfig"]["AutoRemove"])
        self.assertEqual(old["Config"],{"User":"1000:1000","Env":["VAR=x"]})
        old["HostConfig"]["AutoRemove"]=True
        with self.assertRaisesRegex(ValueError,"runtime-incompatible"):
            replacement_config(old,image,self.origin)

    def test_legacy_still_rejects_mixed_images(self):
        import a6_link_preflight as legacy
        from unittest.mock import patch
        with patch.object(legacy,"_inspect",return_value={"image":runner.BUILD}):
            result=legacy.link_preflight(lambda _:None, [], {}, lock_verified=True, hold_value="true")
        self.assertEqual(result["blocked"],["window_in_progress"])
        with patch.object(legacy,"_terminal",return_value=True), patch.object(legacy,"_probe",return_value=""), patch.object(legacy,"_inspect",return_value={"image":runner.BUILD}):
            result=legacy.link_preflight(lambda _:None, [], {"binding":{"nodeDigest":self.origin["node"]["image"]}},
                                         lock_verified=True,hold_value="true")
        self.assertEqual(result["blocked"],["digest_mismatch"])


if __name__ == "__main__":
    unittest.main()
