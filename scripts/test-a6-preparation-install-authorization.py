"""Install authorization rehearsal. No cryptographic signing, Docker or VM."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import a6_node_authorization_ec0c73e as v2
import a6_node_operational_registry as registry
import a6_preparation_install_authorization as install
from a6_node_only_executor import TARGET
from a6_preparation_artifact_ec0c73e import IMAGE_ID as BUILD, OVERLAY, pinned_evidence


class InstallOnlyAuthorization(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).with_name("test-a6-node-only-executor.py")
        self.fixture = runpy.run_path(str(path))["NodeOnlyExecutor"]()
        self.fixture.setUp()
        self.origin = self.fixture.origin
        self.origin["jvm"]["image"] = install.PRESERVED_JVM_DIGEST
        self.evidence = pinned_evidence()
        self.now = 1_796_941_500
        self.report = self.fixture.official(self.origin, lambda: True)
        self.backup = self.fixture.backup(self.origin["sourceWindow"])
        self.images = {s: {"dockerId": pin, "digest": pin} for s, pin in v2._digests().items()}
        self.health = {
            **{k: self.origin[k] for k in ("sourceWindow","sourcePlanHash")},
            "checkedAt": self.now-10, "operation": "isolated-health-check",
            "productionChanged": False, "purpose": "odisseu-isolated-candidate-health-v1",
            "sha": v2.SHA, "version": v2.VERSION, "sourceBuildRun": v2.BUILD,
            "sourceArtifactZips": v2._zips(),
            "verified": {s: {"digest": pin, "health": "healthy"} for s, pin in v2._digests().items()},
        }
        self.raw = registry._bytes(self.health) + b"\n"
        self.ref = {"workflow": v2.WORKFLOW, "sourceRef": v2.REF, "workflowCommit": "a"*40,
                    "subjectSha256": hashlib.sha256(self.raw).hexdigest()}
        self.baseline = install.authorization_fields(self.origin, self.evidence,
            transaction="c"*48, issued_at=self.now-5, expires_at=self.now+30)
        self.auth = {**self.baseline, "purpose": install.PURPOSE, "action": install.ACTION,
                     "candidateVersion": v2.VERSION, "candidateSha": v2.SHA,
                     "candidateImages": deepcopy(self.images), "manifestSha256": v2.MANIFEST,
                     "sigstoreProof": self.ref.copy()}
        # Mock responses only: there is no real signing key in this test.
        self.bundle = object()
        self.attest = Mock(side_effect=lambda raw,bundle,**ref: raw == self.raw and bundle is self.bundle
                           and ref == {**self.ref, "now": self.now})
        self.verify_operator = Mock(side_effect=lambda raw,sig:
                                     raw == registry._bytes(self.auth) and sig == b"t"*64)
        self.temp = TemporaryDirectory(prefix="prepare-node-model-")
        self.addCleanup(self.temp.cleanup)
        self.ledger = Path(self.temp.name)
        self.model = Mock(side_effect=self.replacement)

    def replacement(self, before, digest, mounts):
        self.assertEqual(digest, BUILD)
        self.assertEqual(mounts, registry.SCOPE_MOUNTS)
        self.assertEqual(len(list(self.ledger.glob("*.json"))), 1)
        before["node"].update(id="9"*64, image=digest, revision=OVERLAY,
                              mounts=before["node"]["mounts"]+list(mounts))
        return before

    def run_rehearsal(self, **kw):
        inputs = dict(authorization=self.auth, signature=b"t"*64,
                      snapshot=lambda: self.origin, held=lambda:True, holders=lambda:True,
                      report=self.report, backup=self.backup, exact_candidate_images=self.images,
                      artifact=self.evidence, health_raw=self.raw, health_bundle=self.bundle,
                      attest_health=self.attest, verify_operator=self.verify_operator,
                      clock=lambda: self.now)
        return install.rehearse(ledger=self.ledger, model=self.model, **{**inputs, **kw})

    def test_exact_install_before_readiness_exists_never_grants_any_other_action(self):
        before=deepcopy(self.origin)
        out=self.run_rehearsal()
        self.assertEqual(out, {"purpose": "odisseu-preparation-install-rehearsal-v1",
                               "productionChanged":False,"nodeImageSha":OVERLAY,
                               "jvmImageSha":self.origin["jvm"]["revision"],
                               "linkAuthorized":False,"deployAuthorized":False,"announcementAuthorized":False})
        self.assertEqual(self.origin,before)
        self.assertNotIn("readinessSha256",self.auth)
        self.verify_operator.assert_called_once()
        obj=json.loads(next(self.ledger.glob("*.json")).read_bytes())
        self.assertEqual(obj["purpose"],"odisseu-preparation-install-attempt-v1")
        self.assertFalse(obj["linkAuthorized"] or obj["deployAuthorized"] or obj["announcementAuthorized"])
        with self.assertRaisesRegex(ValueError, "v2-required"):
            v2.verify_authorization(authorization=self.auth, **dict.fromkeys((
                "signature","read_origin","held","holders","report","backup","exact_images",
                "artifact","health_raw","health_bundle","readiness_raw","readiness_envelope",
                "attest_health","authenticate_readiness","verify_operator_signature","clock")))

    def test_atomic_one_use_even_with_concurrency(self):
        def attempt():
            try:
                return self.run_rehearsal()["purpose"]
            except (ValueError, FileExistsError):
                return "refused"
        with ThreadPoolExecutor(max_workers=2) as jobs:
            out=list(jobs.map(lambda _:attempt(),range(2)))
        self.assertCountEqual(out,["odisseu-preparation-install-rehearsal-v1","refused"])
        self.model.assert_called_once()
        self.assertEqual(attempt(),"refused")

    def test_failure_after_consume_does_not_restore_authorization(self):
        self.model.side_effect=RuntimeError("synthetic driver failure")
        with self.assertRaisesRegex(RuntimeError,"synthetic"):
            self.run_rehearsal()
        self.assertEqual(len(list(self.ledger.glob("*.json"))),1)
        self.model.side_effect=self.replacement
        with self.assertRaises(ValueError):
            self.run_rehearsal()
        self.model.assert_called_once()

    def test_forbidden_actions_fields_and_signature_are_rejected_before_model(self):
        for action in ("link","deploy","announce","replace-jvm"):
            with self.subTest(action=action),self.assertRaisesRegex(ValueError,"purpose-required"):
                self.run_rehearsal(authorization={**self.auth,"action":action})
        for key in self.auth:
            with self.subTest(key=key),self.assertRaises(ValueError):
                self.run_rehearsal(authorization={**self.auth,key:None})
        with self.assertRaisesRegex(ValueError,"fields-mismatch"):
            self.run_rehearsal(authorization={**self.auth,"readinessSha256":"a"*64})
        with self.assertRaisesRegex(ValueError,"operator-invalid"):
            self.run_rehearsal(signature=b"o"*64)  # observer and other keys are not the operator
        self.assertFalse(list(self.ledger.iterdir()))
        self.model.assert_not_called()

    def test_hotfix_old_lab_expired_and_observer_evidence_refused(self):
        for sha in (TARGET,self.origin["jvm"]["revision"]):
            with self.subTest(sha=sha),self.assertRaisesRegex(ValueError,"health-mismatch"):
                self.run_rehearsal(health_raw=registry._bytes({**self.health,"sha":sha})+b"\n")
        with self.assertRaisesRegex(ValueError,"health-mismatch"):
            self.run_rehearsal(health_raw=registry._bytes({**self.health,
                "purpose":"odisseu-link-executor-readiness-v1"})+b"\n")
        with self.assertRaisesRegex(ValueError,"sigstore-unverified"):
            self.run_rehearsal(health_bundle="laboratory")
        with self.assertRaisesRegex(ValueError,"health-stale"):
            self.run_rehearsal(health_raw=registry._bytes({**self.health,
                "checkedAt":self.now-v2.HEALTH_MAX_AGE})+b"\n")
        with self.assertRaisesRegex(ValueError,"expired"):
            self.run_rehearsal(clock=lambda:self.now+30)
        self.verify_operator.assert_not_called()
        self.model.assert_not_called()

    def test_hold_lock_datomic_rollback_plan_artifact_and_jvm_do_not_drift(self):
        for kw in (dict(held=lambda:False),dict(holders=lambda:False),dict(report={}),dict(backup={}),
                   dict(artifact={**self.evidence,"imageId":"sha256:"+"a"*64}),
                   dict(exact_candidate_images={}),dict(snapshot=lambda:{**self.origin,"hold":False})):
            with self.subTest(kw=kw.keys()),self.assertRaises(ValueError):
                self.run_rehearsal(**kw)
        jvm={**self.origin["jvm"],"image":"sha256:"+"9"*64}
        self.origin["jvm"]=jvm
        self.backup=self.fixture.backup(self.origin["sourceWindow"])
        with self.assertRaisesRegex(ValueError,"jvm-mismatch"):
            self.run_rehearsal()
        self.model.assert_not_called()

    def test_bad_model_cannot_record_success(self):
        def bad(before,digest,mounts):
            after=self.replacement(before,digest,mounts)
            after["node"]["mounts"].pop()
            return after
        self.model.side_effect=bad
        with self.assertRaisesRegex(ValueError,"mounts-mismatch"):
            self.run_rehearsal()
        self.assertEqual(len(list(self.ledger.glob("*.json"))),1)

    def test_model_rejects_protected_drift_and_wrong_node(self):
        def good():
            d=deepcopy(self.origin)
            d["node"].update(id="9"*64,image=BUILD,revision=OVERLAY,
                             mounts=d["node"]["mounts"]+list(registry.SCOPE_MOUNTS))
            return d
        for field in ("jvm","datomic","rollbackNode","rollbackJvm","sourceWindow","sourcePlanHash",
                      "checkpointHash","hold"):
            observed=good()
            if field=="hold": observed[field]=False
            elif isinstance(observed[field],dict):
                key="observationHash" if field=="datomic" else "id"
                observed[field][key]="e"*64
            elif field=="sourceWindow": observed[field]="different-window"
            else: observed[field]="e"*64
            with self.subTest(field=field),self.assertRaises(ValueError):
                install._check_model(self.origin,observed)
        observed=good()
        observed["node"]["image"]="sha256:"+"e"*64
        with self.assertRaisesRegex(ValueError,"observed-node-mismatch"):
            install._check_model(self.origin,observed)


if __name__=="__main__":
    unittest.main()
