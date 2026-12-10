import copy
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import a6_node_operational_registry as reg
from a6_node_transition_registrar import BASE, PINS


class NodeOperationalRegistration(unittest.TestCase):
    def setUp(self):
        def container(n,running):
            return {"id":n*64,"image":"sha256:"+n*64,"revision":BASE,
                    "running":running,"state":"running" if running else "exited",
                    "autoRemove":False,"mounts":[{"Destination":"/app/data","Type":"volume"}]}
        self.orig={"sourceWindow":"test-source-window","sourcePlanHash":"a"*64,"checkpointHash":"b"*64,
                   "hold":True,"datomic":{"name":"odisseu-a6-cutover-datomic","observationHash":"c"*64},
                   "node":container("1",True),"jvm":container("2",True),
                   "rollbackNode":container("3",False),"rollbackJvm":container("4",False)}
        self.art={"scope":"node-preparation-only","baseRevision":BASE,"overlayRevision":"f"*40,
                  "imageId":"sha256:"+"5"*64,"archiveSha256":"e"*64,"changes":{p:"d"*64 for p in PINS}}
        self.active=copy.deepcopy(self.orig)
        self.active["node"].update(id="6"*64,image=self.art["imageId"],revision=self.art["overlayRevision"],
                                   mounts=self.orig["node"]["mounts"]+list(reg.SCOPE_MOUNTS))
        self.params=dict(before=self.orig,observed=self.active,artifact=self.art,
            authorization=reg.authorization_fields(before=self.orig,artifact=self.art,transaction="7"*48,
                                                    issued_at=100,expires_at=200),
            signature=b"x"*64,verify_operator_signature=lambda raw,sig:raw==reg._bytes(self.params["authorization"])
                and sig==b"x"*64,clock=lambda:150)

    def verify(self,**changes):
        return reg.verify_observed_registration(**{**self.params,**changes})

    def test_accepts_node_only_with_separate_authorization(self):
        result=self.verify()
        self.assertEqual(result["authorization"]["nodeImageSha"],self.art["overlayRevision"])
        self.assertEqual(result["authorization"]["jvmImageSha"],BASE)
        self.assertFalse(result["fullDeployAuthorized"])

    def test_rehearsal_or_old_signature_cannot_authorize(self):
        for doc in ({"purpose":"odisseu-node-only-transition-rehearsal-v1","nodeImageSha":"f"*40},
                    {**self.params["authorization"],"purpose":"odisseu-link-executor-readiness-v1"}):
            with self.assertRaises(ValueError):
                self.verify(authorization=doc)
        for other in (b"",b"y"*64):
            with self.assertRaises(ValueError):
                self.verify(signature=other)
        with self.assertRaisesRegex(ValueError,"expired"):
            self.verify(clock=lambda:200)

    def test_rejects_changed_jvm_datomic_rollback_or_seal(self):
        for field,value in (("jvm",{"bad":True}),("datomic",{"name":"odisseu-a6-cutover-datomic","observationHash":"8"*64}),
                            ("rollbackNode",{**self.active["rollbackNode"],"revision":"a"*40}),
                            ("rollbackJvm",{**self.active["rollbackJvm"],"revision":"a"*40}),
                            ("sourcePlanHash","d"*64),("checkpointHash","d"*64)):
            with self.subTest(field=field),self.assertRaises(ValueError):
                self.verify(observed={**self.active,field:value})

    def test_rejects_wrong_node_or_grants_other_than_exact_mounts(self):
        with self.assertRaisesRegex(ValueError,"observed-node-mismatch"):
            self.verify(observed=self.orig)
        for field,value in (("image","sha256:"+"9"*64),("revision",BASE)):
            with self.subTest(field=field),self.assertRaisesRegex(ValueError,"observed-node-mismatch"):
                self.verify(observed={**self.active,"node":{**self.active["node"],field:value}})
        a=copy.deepcopy(self.active); a["node"]["mounts"]=a["node"]["mounts"][:-1]
        with self.assertRaisesRegex(ValueError,"mounts-mismatch"):
            self.verify(observed=a)

    def test_docker_mount_order_is_not_identity_drift(self):
        mounts=[{"Destination":"/b","Source":"/source2"},{"Destination":"/a","Source":"/source1"}]
        self.assertEqual(reg.canonical_docker_mounts(mounts),reg.canonical_docker_mounts(mounts[::-1]))
        self.assertEqual(reg.canonical_docker_mounts(mounts)[0],mounts[1])
        with self.assertRaisesRegex(ValueError,"duplicate"):
            reg.canonical_docker_mounts([mounts[0],mounts[0]])

    def test_registration_is_append_once(self):
        with tempfile.TemporaryDirectory() as temp:
            doc=self.verify();p=Path(temp)
            name=reg._put_new(p,doc)
            self.assertEqual((p/name).read_bytes(),reg._bytes(doc)+b"\n")
            with self.assertRaisesRegex(ValueError,"already-used"):
                reg._put_new(p,doc)
            self.assertEqual(list(p.iterdir()),[p/name])

    def test_register_unprivileged_fails_before_read_or_write(self):
        def no(*a,**k):
            self.fail("unexpected operation")
        args=dict(before=self.orig,read_running_official=no,verify_artifact=no,
                  authorization=self.params["authorization"],signature=b"x"*64,
                  official_lock=no,held=no,clock=no)
        with patch.object(reg.os,"geteuid",return_value=1000):
            with self.assertRaisesRegex(ValueError,"root-required"):
                reg.register_observed(**args)


if __name__=="__main__":
    unittest.main()
