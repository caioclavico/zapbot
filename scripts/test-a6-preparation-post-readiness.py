"""End-to-end record reconciliation with an inert Docker backend; no signing."""
from copy import deepcopy
import json
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

from a6_link_canonical_host import CanonicalEc0c73eHostAdapter
from a6_link_executor_readiness import candidate_readiness_ec0c73e
import a6_node_authorization_trust_ec0c73e as trust
import a6_preparation_post_readiness as post


class PostInstallReadiness(unittest.TestCase):
    def setUp(self):
        cls=runpy.run_path(str(Path(__file__).with_name("test-a6-preparation-install-executor.py")))["PreparationExecutor"]
        self.helper=cls()
        self.helper.setUp()
        self.addCleanup(self.helper.doCleanups)
        self.f=self.helper.fixture
        self.f.ref["workflowCommit"]=trust.HEALTH_WORKFLOW_COMMIT
        self.f.auth["sigstoreProof"]=self.f.ref.copy()
        self.record=self.helper.execute()
        self.attempt=json.loads(next(self.f.ledger.glob("*.json")).read_bytes())
        self.observed=self.helper.engine.snapshot()
        self.retained={**self.attempt["priorNode"],"running":False,"state":"exited"}

    def verify(self,**kw):
        params=dict(attempt=self.attempt,record=self.record,observed=self.observed,
                    retained=self.retained,clock=lambda:self.f.now+130,
                    verify_operator=self.f.verify_operator)
        return post.reconcile(**{**params,**kw})

    def test_mixed_install_valid_with_sealed_origin_and_unsigned_35s_body(self):
        origin=self.f.origin
        source={**self.f.backup["plan"]}
        plan={"window":origin["sourceWindow"],"sha":origin["node"]["revision"],
              "node":source["nodeDigest"][7:],"jvm":source["jvmDigest"][7:]}
        pin=origin["sourcePlanHash"]
        read_plan=lambda:(deepcopy(plan),pin)
        hits=[]
        def groups():
            hits.append(True)
            return ["54321@g.us","12345@g.us"]
        host=CanonicalEc0c73eHostAdapter(read_plan=read_plan,
            official_preflight=lambda **_:self.verify(),
            read_images=lambda sha:self.f.images,
            read_backup=lambda _:self.f.backup,read_active_groups=groups)
        body=candidate_readiness_ec0c73e(host=host,read_plan=read_plan,
            read_images=host.read_images,clock=lambda:self.f.now+130)
        self.assertEqual(len(hits),2)
        self.assertEqual(body["sha"],self.f.auth["candidateSha"])
        self.assertEqual(body["expiresAt"]-body["checkedAt"],35)
        self.assertFalse(body["deployStarted"])
        self.assertNotIn("@g.us",json.dumps(body))
        self.assertNotIn("signature",body)
        self.assertEqual(self.observed["jvm"],origin["jvm"])
        self.assertEqual(self.observed["datomic"],origin["datomic"])
        for field in ("sourceWindow","sourcePlanHash","checkpointHash","rollbackNode","rollbackJvm","hold"):
            self.assertEqual(self.observed[field],origin[field])

    def test_missing_records_wrong_hash_and_untrusted_signer_fail_closed(self):
        for kw in ({"record":None},{"attempt":None},
                   {"record":{**self.record,"attemptHash":"f"*64}},
                   {"record":{**self.record,"observedNodeHash":"f"*64}},
                   {"record":{**self.record,"signature":"05"*64}},
                   {"verify_operator":lambda *_:False}):
            with self.subTest(case=kw.keys()),self.assertRaises(ValueError):
                self.verify(**kw)

    def test_divergent_jvm_datomic_and_each_rollback_fail(self):
        for k in ("jvm","datomic","rollbackNode","rollbackJvm"):
            observed=deepcopy(self.observed)
            key="observationHash" if k=="datomic" else "id"
            observed[k][key]="e"*64
            with self.subTest(k=k),self.assertRaises(ValueError):
                self.verify(observed=observed)
        with self.assertRaisesRegex(ValueError,"retained-node-drift"):
            self.verify(retained={**self.retained,"autoRemove":True})

    def test_attempt_outside_its_window_and_any_transitive_grant_are_refused(self):
        attempt={**self.attempt,"reservedAt":self.record["authorization"]["expiresAt"]}
        record={**self.record,"attemptHash":post.checksum(attempt)}
        with self.assertRaisesRegex(ValueError,"reservation-time"):
            self.verify(attempt=attempt,record=record)
        with self.assertRaisesRegex(ValueError,"unexpected-grant"):
            self.verify(record={**self.record,"linkAuthorized":True})

    def test_enrolled_reader_is_root_only_and_never_starts_a_service(self):
        with patch.object(post.os,"geteuid",return_value=1000), \
             patch.object(post,"host_after_install") as next_call:
            with self.assertRaisesRegex(ValueError,"root-required"):
                post.host_after_install_enrolled(transaction="a"*48,health_raw=b"",health_bundle=b"")
            next_call.assert_not_called()


if __name__=="__main__":
    unittest.main()
