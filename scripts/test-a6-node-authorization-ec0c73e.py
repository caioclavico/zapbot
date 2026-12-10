"""Isolated v2 format tests. No keys, signatures, Docker, host or networking."""
from copy import deepcopy
import runpy
from pathlib import Path
import unittest
from unittest.mock import Mock

import a6_node_authorization_ec0c73e as v2
import a6_node_operational_registry as registry
from a6_node_only_executor import TARGET as OLD_TARGET


class AuthorizationContract(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).with_name("test-a6-node-only-executor.py")
        self.fixture = runpy.run_path(str(path))["NodeOnlyExecutor"]()
        self.fixture.setUp()
        self.now = 1_796_941_500
        self.origin = self.fixture.origin
        self.artifact = self.fixture.evidence
        self.images = {s: {"dockerId": pin, "digest": pin} for s, pin in v2._digests().items()}
        self.baseline = registry.authorization_fields(before=self.origin, artifact=self.artifact,
            transaction="a"*48, issued_at=self.now - 5, expires_at=self.now + 30)
        origin = {s: self.origin[s] for s in ("sourceWindow", "sourcePlanHash")}
        self.health = {
            **origin, "checkedAt": self.now - 10, "operation": "isolated-health-check",
            "productionChanged": False, "purpose": "odisseu-isolated-candidate-health-v1",
            "sha": v2.SHA, "version": v2.VERSION, "sourceBuildRun": v2.BUILD,
            "sourceArtifactZips": v2._zips(),
            "verified": {s: {"digest": pin, "health": "healthy"} for s, pin in v2._digests().items()},
        }
        self.ready = {
            **origin, "checkedAt": self.now - 2, "expiresAt": self.now + 33,
            "purpose": "odisseu-link-executor-readiness-v1", "sha": v2.SHA, "version": v2.VERSION,
            "images": deepcopy(self.images), "deployStarted": False,
            **{k: True for k in v2.DEPS},
        }
        self.health_raw = registry._bytes(self.health) + b"\n"
        self.ready_raw = registry._bytes(self.ready)
        self.ref = {"workflow": v2.WORKFLOW, "sourceRef": v2.REF, "workflowCommit": "f"*40,
                    "subjectSha256": v2._hash(self.health_raw)}
        self.doc = {**self.baseline, "purpose": v2.PURPOSE, "candidateSha": v2.SHA,
                    "candidateVersion": v2.VERSION, "candidateImages": deepcopy(self.images),
                    "manifestSha256": v2.MANIFEST, "sigstoreProof": self.ref.copy(),
                    "readinessSha256": v2._hash(self.ready_raw)}
        # Sentinels stand in for independent, trusted verifier answers only.
        self.attest = Mock(side_effect=lambda raw, bundle, **ref:
                           raw == self.health_raw and bundle is self.bundle
                           and ref == {**self.ref, "now": self.now})
        self.bundle = object()
        self.executor = object()
        self.authenticate = Mock(side_effect=lambda raw, e: raw == self.ready_raw and e is self.executor)
        self.operator = Mock(side_effect=lambda raw, sig:
                             raw == registry._bytes(self.doc) and sig == b"x"*64)

    def verify(self, **kw):
        args = dict(authorization=self.doc, signature=b"x"*64, read_origin=lambda: self.origin,
                    held=lambda: True, holders=lambda: True, report=self.fixture.official(self.origin, lambda: True),
                    backup=self.fixture.backup(self.origin["sourceWindow"]), exact_images=self.images,
                    artifact=self.artifact, health_raw=self.health_raw, health_bundle=self.bundle,
                    readiness_raw=self.ready_raw, readiness_envelope=self.executor,
                    attest_health=self.attest, authenticate_readiness=self.authenticate,
                    verify_operator_signature=self.operator, clock=lambda: self.now)
        return v2.verify_authorization(**{**args, **kw})

    def test_exact_candidate_reaches_each_independent_check_without_mutation(self):
        saved = deepcopy(self.origin)
        self.assertTrue(self.verify())
        self.assertEqual(self.origin, saved)
        self.attest.assert_called_once_with(self.health_raw, self.bundle, **self.ref, now=self.now)
        self.authenticate.assert_called_once_with(self.ready_raw, self.executor)
        self.operator.assert_called_once()

    def test_v1_and_old_target_refused_before_signature(self):
        for doc in (self.baseline, {**self.doc, "candidateSha": OLD_TARGET}):
            with self.subTest(purpose=doc["purpose"]), self.assertRaises(ValueError):
                self.verify(authorization=doc)
        self.operator.assert_not_called()

    def test_each_signed_field_and_extras_are_checked(self):
        for field in self.doc:
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.verify(authorization={**self.doc, field: None})
        with self.assertRaises(ValueError):
            self.verify(authorization={**self.doc, "extra": True})
        self.operator.assert_not_called()

    def test_hotfix_and_old_health_or_readiness_are_refused(self):
        for sha in (OLD_TARGET, self.origin["jvm"]["revision"]):
            with self.subTest(sha=sha), self.assertRaisesRegex(ValueError, "health-mismatch"):
                self.verify(health_raw=registry._bytes({**self.health, "sha": sha}) + b"\n")
            with self.subTest(sha=sha), self.assertRaisesRegex(ValueError, "ready-mismatch"):
                self.verify(readiness_raw=registry._bytes({**self.ready, "sha": sha}))
        self.operator.assert_not_called()

    def test_expired_evidence_and_authorization(self):
        for name, doc, ttl, line in (("health", self.health, 600, b"\n"), ("readiness", self.ready, 35, b"")):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "stale"):
                raw = registry._bytes({**doc, "checkedAt": self.now-ttl}) + line
                self.verify(**{name+"_raw": raw})
        with self.assertRaisesRegex(ValueError, "expired"):
            self.verify(clock=lambda: self.now + 30)

    def test_wrong_trust_sources_and_operator_are_refused(self):
        for kwargs, code in (({"readiness_envelope": "laboratory"}, "executor-untrusted"),
                             ({"readiness_envelope": "observer"}, "executor-untrusted"),
                             ({"health_bundle": "unverified"}, "sigstore-unverified")):
            with self.subTest(kwargs=kwargs), self.assertRaisesRegex(ValueError, code):
                self.verify(**kwargs)
        self.operator.assert_not_called()
        with self.assertRaisesRegex(ValueError, "operator-invalid"):
            self.verify(signature=b"y"*64)

    def test_origin_and_preflight_fail_closed(self):
        for kwargs in ({"held": lambda: False}, {"holders": lambda: False}, {"report": {}}, {"backup": {}}, {"exact_images": {}},
                       {"artifact": {**self.artifact, "changes": {}}},
                       {"read_origin": lambda: {**self.origin, "hold": False}}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.verify(**kwargs)
        for key, value in (("datomic", {**self.origin["datomic"], "observationHash": "a"*64}),
                           ("sourcePlanHash", "f"*64), ("checkpointHash", "f"*64),
                           ("node", {**self.origin["node"], "mounts": []}),
                           ("jvm", deepcopy(self.origin["rollbackJvm"])),
                           ("rollbackNode", self.origin["rollbackJvm"]),
                           ("rollbackJvm", self.origin["rollbackNode"])):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.verify(read_origin=lambda: {**self.origin, key:value})
        self.operator.assert_not_called()

    def test_origin_and_clock_rechecked_after_verifiers(self):
        read = Mock(side_effect=[self.origin, {**self.origin, "checkpointHash": "a"*64}])
        with self.assertRaisesRegex(ValueError, "origin-drift"):
            self.verify(read_origin=read)
        with self.assertRaisesRegex(ValueError, "origin-drift"):
            self.verify(holders=Mock(side_effect=[True, False]))
        with self.assertRaisesRegex(ValueError, "expired"):
            self.verify(clock=Mock(side_effect=[self.now, self.now + 30]))


if __name__ == "__main__":
    unittest.main()
