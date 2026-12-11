"""Verify-only adapter tests; no signing or network calls."""
import base64
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import a6_node_authorization_trust_ec0c73e as trust


class EnrolledTrust(unittest.TestCase):
    def setUp(self):
        self.now = 1796941500
        self.raw = b'{"checkedAt":1796941500,"sha":"fixture"}'
        self.env = dict(method="POST", path=trust.PATH, runner="test-runner",
                        stamp=str(self.now), nonce="a"*48,
                        signature=base64.urlsafe_b64encode(b"x"*64).decode().rstrip("="),
                        body=b'{"sha":"fixture", "checkedAt":1796941500}')
        self.runner = patch.object(trust, "RUNNER_SHA256", trust._sha(b"test-runner"))
        self.runner.start()
        self.addCleanup(self.runner.stop)
        self.ref = dict(workflow=trust.contract.WORKFLOW, sourceRef=trust.contract.REF,
                        workflowCommit=trust.HEALTH_WORKFLOW_COMMIT,
                        subjectSha256=trust._sha(self.raw), now=self.now)

    def test_transport_signs_exact_wire_bytes_and_requires_same_canonical_receipt(self):
        msg, sig = trust._executor_message(self.raw, self.env, now=self.now)
        self.assertEqual(sig, b"x"*64)
        self.assertEqual(msg, ("odisseu-link-vm-transport-v1\nPOST " + trust.PATH
            + "\ntest-runner\n" + str(self.now) + "\n" + "a"*48
            + "\n" + trust._sha(self.env["body"]) + "\n").encode())
        alternate = {**self.env, "body": self.raw}
        self.assertNotEqual(trust._executor_message(self.raw, alternate, now=self.now)[0], msg)

    def test_rejects_wrong_route_actor_envelope_replay_age_body_and_duplicate(self):
        for field, value in (("runner", "different-runner"), ("path", "/api/window-link/ready"),
                             ("method", "GET"), ("stamp", str(self.now - 26)), ("nonce", "bad"),
                             ("body", b'{"sha":"wrong"}'),
                             ("body", b'{"sha":"duplicate","sha":"fixture","checkedAt":1796941500}')):
            with self.subTest(field=field), self.assertRaises(ValueError):
                trust._executor_message(self.raw, {**self.env, field: value}, now=self.now)
        with self.assertRaises(ValueError):
            trust._executor_message(self.raw, {**self.env, "trust": "production"}, now=self.now)

    def test_sigstore_pins_ref_workflow_commit_and_raw_before_external_tool(self):
        with patch.object(trust.health, "verified") as verified:
            for field in self.ref.keys() - {"now"}:
                with self.subTest(field=field):
                    self.assertFalse(trust._sigstore(self.raw, b"bundle", **{**self.ref, field: "x"}))
            self.assertFalse(trust._sigstore(self.raw+b" ", b"bundle", **self.ref))
            verified.assert_not_called()

    def test_sigstore_passes_snapshot_exactly_and_uses_fixed_gh(self):
        def verify(receipt, bundle, commit, **kw):
            self.assertEqual(receipt.read_bytes(), self.raw)
            self.assertEqual(bundle.read_bytes(), b"bundle")
            self.assertEqual(commit, trust.HEALTH_WORKFLOW_COMMIT)
            self.assertEqual(kw, {"now": self.now, "gh_executable": trust.GH})
            return json.loads(self.raw)
        with patch.object(trust.registry, "_trusted", return_value=trust.GH), \
             patch.object(trust.health, "verified", side_effect=verify) as verifier:
            self.assertTrue(trust._sigstore(self.raw, b"bundle", **self.ref))
            verifier.assert_called_once()

    def test_missing_or_wrong_roots_fail_before_signature_verification(self):
        with patch.object(trust.registry, "_trusted", side_effect=FileNotFoundError), \
             patch.object(trust.time, "time", return_value=self.now), \
             patch.object(trust.registry, "operator_signature") as operator, \
             patch.object(trust.subprocess, "run") as openssl:
            self.assertFalse(trust._operator_signature(self.raw, b"x"*64))
            self.assertFalse(trust._executor_signature(self.raw, self.env))
            operator.assert_not_called()
            openssl.assert_not_called()
        with tempfile.TemporaryDirectory() as folder:
            key = Path(folder)/"key.der"
            key.write_bytes(bytes.fromhex("302a300506032b6570032100") + b"o"*32)
            with patch.object(trust.registry, "_trusted", return_value=key):
                with self.assertRaisesRegex(ValueError, "key-not-enrolled"):
                    trust._read_enrolled_key(key, trust.EXECUTOR_SPKI_SHA256)

    def test_detached_entry_uses_only_enrolled_verifiers(self):
        with patch.object(trust.contract, "verify_authorization", return_value=True) as contract:
            self.assertTrue(trust.verify_with_enrolled_trust(
                **dict.fromkeys(("authorization", "signature", "read_origin", "held", "holders",
                    "report", "backup", "exact_images", "artifact", "health_raw", "health_bundle",
                    "readiness_raw", "readiness_envelope"))))
            used = contract.call_args.kwargs
            self.assertIs(used["attest_health"], trust._sigstore)
            self.assertIs(used["authenticate_readiness"], trust._executor_signature)
            self.assertIs(used["verify_operator_signature"], trust._operator_signature)


if __name__ == "__main__":
    unittest.main()
