import copy
import unittest

from a6_root_backup import rehearse_node_only_registration
from a6_node_transition_registrar import BASE, PINS


class NodeOnlyRegistration(unittest.TestCase):
    def setUp(self):
        def c(n,running):
            return {"id":n*64,"image":"sha256:"+n*64,"revision":BASE,
                    "running":running,"state":"running" if running else "exited",
                    "autoRemove":False,"mounts":[{"type":"volume","name":"fixture"}]}
        self.state={"sourceWindow":"test-source-window","sourcePlanHash":"b"*64,"checkpointHash":"c"*64,
                    "hold":True,"datomic":{"name":"odisseu-a6-cutover-datomic","observationHash":"d"*64},
                    "node":c("1",True),"jvm":c("2",True),"rollbackNode":c("3",False),"rollbackJvm":c("4",False)}
        self.artifact={"scope":"node-preparation-only","baseRevision":BASE,"overlayRevision":"a"*40,
                       "imageId":"sha256:"+"5"*64,"archiveSha256":"e"*64,"changes":{p:"f"*64 for p in PINS}}

    def proposal(self,x,e):
        x["node"].update(id="9"*64, image=e["imageId"],revision=e["overlayRevision"])
        return x

    def run_trial(self,propose=None,read=None):
        return rehearse_node_only_registration(read_guarded_origin=read or (lambda:copy.deepcopy(self.state)),
            verify_artifact=lambda:copy.deepcopy(self.artifact),propose_node=propose or self.proposal)

    def test_accepts_node_and_keeps_jvm_identity(self):
        state=copy.deepcopy(self.state)
        r=self.run_trial()
        self.assertEqual((r["nodeImageSha"],r["nodeDigest"]),
                         (self.artifact["overlayRevision"],self.artifact["imageId"]))
        self.assertEqual((r["jvmImageSha"],r["jvmDigest"]),(BASE,state["jvm"]["image"]))
        self.assertIs(r["registeredForRehearsal"],True)
        self.assertIs(r["acceptedForDeploy"],False)
        self.assertIs(r["productionChanged"],False)
        self.assertEqual(self.state,state)

    def assert_protected(self,key,value,error):
        def altered(x,e):
            x=self.proposal(x,e)
            x[key]=value
            return x
        with self.assertRaisesRegex(ValueError,error):
            self.run_trial(altered)

    def test_refuses_jvm_replacement_or_label_change(self):
        for field,value in (("image","sha256:"+"8"*64),("revision","8"*40),("id","8"*64)):
            j=copy.deepcopy(self.state["jvm"]);j[field]=value
            self.assert_protected("jvm",j,"transition-jvm-changed")

    def test_refuses_wrong_node_image_or_revision_or_reused_container(self):
        for field,value in (("image","sha256:"+"8"*64),("revision",BASE),("id",self.state["node"]["id"])):
            def wrong(x,e):
                x=self.proposal(x,e);x["node"][field]=value;return x
            with self.assertRaisesRegex(ValueError,"node-identity-mismatch"):
                self.run_trial(wrong)

    def test_refuses_datomic_rollbacks_and_sealed_plan_drift(self):
        for key,value,error in (("datomic",{},"datomic-changed"),("rollbackJvm",{},"jvm-rollback-changed"),
            ("rollbackNode",{},"node-rollback-changed"),("sourcePlanHash","a"*64,"sealed-plan-changed"),
            ("checkpointHash","a"*64,"journal-changed"),("sourceWindow","another-window","window-changed"),
            ("hold",False,"hold-changed")):
            self.assert_protected(key,value,error)

    def test_refuses_wrong_scope_or_extra_source_file(self):
        self.artifact["scope"]="auto-deploy"
        with self.assertRaisesRegex(ValueError,"node-artifact-invalid"):
            self.run_trial()
        self.artifact["scope"]="node-preparation-only"
        self.artifact["changes"]["Dockerfile"]="f"*64
        with self.assertRaisesRegex(ValueError,"node-artifact-invalid"):
            self.run_trial()

    def test_refuses_real_origin_drift_after_simulation(self):
        altered=copy.deepcopy(self.state);altered["jvm"]["mounts"].append({"name":"unexpected"})
        values=iter([self.state,altered])
        with self.assertRaisesRegex(ValueError,"origin-drift-during-rehearsal"):
            self.run_trial(read=lambda:next(values))

    def test_no_unsealed_node_mount_change(self):
        def mounts(x,e):
            x=self.proposal(x,e);x["node"]["mounts"].append({"name":"unexpected"});return x
        with self.assertRaisesRegex(ValueError,"node-mount-drift"):
            self.run_trial(mounts)


if __name__=="__main__":
    unittest.main()
