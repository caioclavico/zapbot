#!/usr/bin/env python3
"""Isolated planner and attestation tests: no real VM, Docker, HOLD or deploy."""
import base64
import importlib
import json
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

import a6_post_v3_plan as planner
import a6_plan_oidc as proof
from a6_production_deploy import DeployError

WINDOW, SHA, OLD = "gha-123", "a" * 40, "b" * 40
JVM, NODE, OLD_JVM, OLD_NODE = ["sha256:" + x * 64 for x in "1234"]
POLICY = {"repositoryId": "12", "actorId": "45", "bootstrapWindow": "bootstrap"}
AUDIT = "0" * 64
ANCHOR = {
    "windowId": "bootstrap", "imageSha": OLD, "jvmDigest": OLD_JVM, "nodeDigest": OLD_NODE,
    "rollbackSha": OLD, "rollbackJvmDigest": OLD_JVM, "rollbackNodeDigest": OLD_NODE,
    "auditCodeSha256": AUDIT, "system": "production", "database": "game",
}
PAYLOAD = json.dumps({"sha": SHA, "jvmDigest": JVM, "nodeDigest": NODE, "proof": "fixture"})


def enc(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


class OidcTests(unittest.TestCase):
    def setUp(self):
        self.now = 1000
        self.header = {"alg": "RS256", "kid": "test-key", "typ": "JWT"}
        self.claims = {
            "iss": proof.ISSUER, "aud": proof.binding(WINDOW, SHA, JVM, NODE),
            "repository": proof.REPO, "repository_id": POLICY["repositoryId"],
            "ref": proof.REF, "sha": SHA, "workflow_ref": proof.WORKFLOW, "workflow_sha": SHA,
            "event_name": "workflow_dispatch", "run_id": "123", "run_attempt": "1",
            "actor_id": POLICY["actorId"], "runner_environment": "github-hosted",
            "nbf": 950, "iat": 950, "exp": 1250,
        }

    def token(self, signer=lambda _: b"signature"):
        text = ".".join(enc(json.dumps(part).encode()) for part in (self.header, self.claims))
        return text + "." + enc(signer(text.encode()))

    def verify(self, token=None, **kwargs):
        proof.verify(token or self.token(), WINDOW, SHA, JVM, NODE, POLICY, now=lambda: self.now,
                     fetch=kwargs.pop("fetch", lambda *_: {"keys": [{"kid": "test-key", "kty": "RSA"}]}),
                     **kwargs)

    def test_exact_claims_accepted_and_mismatches_rejected(self):
        signer = lambda _key, _message, sig: sig == b"signature"
        self.verify(signature_check=signer)
        for name, value in {"actor_id": "99", "run_id": "124", "run_attempt": "2",
                            "event_name": "push", "ref": "refs/heads/dev", "workflow_sha": OLD,
                            "repository_id": "13", "exp": 999,
                            "aud": proof.binding(WINDOW, SHA, NODE, JVM)}.items():
            with self.subTest(name=name):
                old = self.claims[name]
                self.claims[name] = value
                try:
                    with self.assertRaisesRegex(DeployError, "post_v3_auto_proof_invalid"):
                        self.verify(signature_check=signer)
                finally:
                    self.claims[name] = old

    def test_real_signature_and_altered_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            key = str(Path(directory) / "test.pem")
            subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-out", key,
                            "-pkeyopt", "rsa_keygen_bits:2048"], check=True, capture_output=True)
            modulus = subprocess.check_output(
                ["openssl", "rsa", "-in", key, "-modulus", "-noout"]).split(b"=")[1].strip()
            verify_keys = lambda *_: {"keys": [{"kid": "test-key", "kty": "RSA",
                                              "n": enc(bytes.fromhex(modulus.decode())), "e": "AQAB"}]}
            token = self.token(lambda body: subprocess.check_output(
                ["openssl", "dgst", "-sha256", "-sign", key], input=body))
            self.verify(token, fetch=verify_keys)
            first, second, sig = token.split(".")
            raw = bytearray(proof._decode(sig))
            raw[-1] ^= 1
            with self.assertRaisesRegex(DeployError, "post_v3_auto_proof_invalid"):
                self.verify(first + "." + second + "." + enc(raw), fetch=verify_keys)

    def test_announcement_audience_cannot_be_replayed_without_or_with_another_preview(self):
        preview='c'*64
        self.claims["aud"] = proof.binding(WINDOW,SHA,JVM,NODE,preview)
        signer = lambda _key, _message, sig: sig == b"signature"
        self.verify(signature_check=signer, announcement_preview=preview)
        for changed in ('', 'e'*64):
            with self.assertRaisesRegex(DeployError,"post_v3_auto_proof_invalid"):
                self.verify(signature_check=signer, announcement_preview=changed)

    def test_read_only_audience_cannot_open_a_deploy_plan(self):
        signer = lambda _key, _message, sig: sig == b"signature"
        for preview in ("", "c" * 64):
            with self.subTest(preview=bool(preview)):
                self.claims["aud"] = proof.binding(WINDOW, SHA, JVM, NODE, preview, check_only=True)
                self.verify(signature_check=signer, announcement_preview=preview, check_only=True)
                with self.assertRaisesRegex(DeployError, "post_v3_auto_proof_invalid"):
                    self.verify(signature_check=signer, announcement_preview=preview)
                self.claims["aud"] = proof.binding(WINDOW, SHA, JVM, NODE, preview)
                with self.assertRaisesRegex(DeployError, "post_v3_auto_proof_invalid"):
                    self.verify(signature_check=signer, announcement_preview=preview, check_only=True)

    def test_master_ref_requires_exact_branch_and_object(self):
        selected = {"ref": proof.REF, "object": {"sha": SHA, "type": "commit"}}
        self.assertEqual(proof.master_head(lambda *_: selected), SHA)
        selected["ref"] = "refs/heads/dev"
        with self.assertRaisesRegex(DeployError, "post_v3_auto_master_unavailable"):
            proof.master_head(lambda *_: selected)


class PlannerTests(unittest.TestCase):
    def setUp(self):
        dir_ = tempfile.TemporaryDirectory()
        self.addCleanup(dir_.cleanup)
        self.path = Path(dir_.name)
        self.hold, self.head = "true", SHA
        self.rows = f"{OLD_JVM}\ttrue\thealthy\n{OLD_NODE}\ttrue\thealthy\n"
        self.installed = self.path / (WINDOW + ".json")
        self.add_patch(planner.os, "geteuid", return_value=0)
        self.add_patch(planner, "PLAN_ROOT", self.path)
        self.add_patch(planner, "_private")
        self.add_patch(planner, "_auto_policy", return_value=POLICY)
        self.add_patch(planner, "_verify_audit_code")
        self.add_patch(planner, "_capacity", return_value={"sufficient": True})
        self.add_patch(proof, "master_head", side_effect=lambda: self.head)
        self.add_patch(proof, "verify", return_value=time.time() + 600)
        self.add_patch(planner.post, "verify_images")
        self.add_patch(planner.post, "plan", side_effect=lambda win:
                       ANCHOR if win == "bootstrap" else json.loads((self.path / (win + ".json")).read_text()))
        hold = type("ReadOnlyHold", (), {"read": lambda _: self.hold})()
        self.add_patch(importlib.import_module("a6_operational_window"), "github_hold", return_value=hold)

    def add_patch(self, *args, **kwargs):
        patcher = patch.object(*args, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def run_plan(self, check=False):
        return planner.automatic(WINDOW, PAYLOAD, check=check, runner=lambda *args, **kwargs:
                                 subprocess.CompletedProcess(args, 0, self.rows, ""))

    def test_check_read_only_then_write_replay_without_legacy_input(self):
        checked = self.run_plan(True)
        self.assertFalse(self.installed.exists())
        self.assertEqual(checked["sha"], SHA)
        self.assertEqual(checked["nodeDigest"], NODE)
        self.assertEqual(checked["jvmDigest"], JVM)
        self.assertTrue(checked["holdProtected"])
        proof.verify.assert_called_once()
        self.assertIs(proof.verify.call_args.kwargs["check_only"], True)
        first = self.run_plan()
        self.assertEqual(first["planSha256"], checked["candidatePlanSha256"])
        self.assertFalse(first["reused"])
        installed = json.loads(self.installed.read_text())
        self.assertEqual(installed["rollbackSha"], OLD)
        self.assertEqual(installed["imageSha"], SHA)
        self.assertEqual(self.installed.stat().st_mode & 0o777, 0o600)
        self.assertTrue(self.run_plan()["reused"])
        self.assertEqual(list(self.path.iterdir()), [self.installed])

    def test_read_only_validates_requested_announcement_before_returning(self):
        payload = json.dumps({**json.loads(PAYLOAD), "announcementPreview": "c" * 64})
        runner = lambda *args, **kwargs: subprocess.CompletedProcess(args, 0, self.rows, "")
        with patch("a6_release_announcement.approved_panel", side_effect=ValueError("wrong approval")):
            with self.assertRaisesRegex(DeployError, "announcement_approval_unavailable"):
                planner.automatic(WINDOW, payload, check=True, runner=runner)
        with patch("a6_release_announcement.approved_panel") as approved:
            self.assertTrue(planner.automatic(WINDOW, payload, check=True, runner=runner)["valid"])
            approved.assert_called_once_with(WINDOW, SHA, "c" * 64)
        self.assertFalse(self.installed.exists())

    def test_canonical_completed_seal_is_required_even_when_registry_matches_images(self):
        import a6_operational_baseline as baseline
        registry = self.path / "registry"
        registry.mkdir()
        self.add_patch(planner, "PLAN_ROOT", registry)
        path=self.path / "official-operational-baseline.json"
        path.write_bytes(b"fixture")
        document={"baselineSha256":"a"*64,"state":{"provenance":{"kind":"canonical-completed-recovery-v1"},
            "jvm":{"imageDigest":OLD_JVM,"revision":OLD},"node":{"imageDigest":OLD_NODE,"revision":OLD}}}
        runner=lambda *a,**kw: subprocess.CompletedProcess(a,0,self.rows,"")
        with patch.object(baseline,"_private_root_file",return_value=b"fixture"), \
             patch.object(baseline,"_checked_seal",return_value=document):
            with patch.object(baseline,"verify_active_baseline",side_effect=baseline.BaselineError("baseline_live_state_diverged_from_seal")):
                with self.assertRaisesRegex(DeployError,"post_v3_auto_baseline_unverified"):
                    planner._rollback_from_registry("bootstrap",runner)
            observed={"verified":True,"baselineSha256":"a"*64,"currentJvm":OLD_JVM,"currentNode":OLD_NODE}
            with patch.object(baseline,"verify_active_baseline",return_value={**observed,"baselineSha256":"b"*64}):
                with self.assertRaisesRegex(DeployError,"post_v3_auto_baseline_unverified"):
                    planner._rollback_from_registry("bootstrap",runner)
            with patch.object(baseline,"_private_root_file",side_effect=[b"fixture",b"changed"]), \
                 patch.object(baseline,"verify_active_baseline",return_value=observed):
                with self.assertRaisesRegex(DeployError,"post_v3_auto_baseline_unverified"):
                    planner._rollback_from_registry("bootstrap",runner)
            with patch.object(baseline,"verify_active_baseline",return_value=observed) as verify:
                self.assertEqual(planner._rollback_from_registry("bootstrap",runner)[:3],(OLD,OLD_JVM,OLD_NODE))
                verify.assert_called_once()
            # Normal successor is equally protected by the baseline CAS;
            # registry ancestry is not authorization if its live seal is stale.
            document["state"]["provenance"]["kind"]="canonical-completed-deploy-v1"
            with patch.object(baseline,"verify_active_baseline",side_effect=baseline.BaselineError("baseline_live_state_diverged_from_seal")):
                with self.assertRaisesRegex(DeployError,"post_v3_auto_baseline_unverified"):
                    planner._rollback_from_registry("bootstrap",runner)
            with patch.object(baseline,"verify_active_baseline",return_value=observed) as verify:
                self.assertEqual(planner._rollback_from_registry("bootstrap",runner)[:3],(OLD,OLD_JVM,OLD_NODE))
                verify.assert_called_once()
            document["state"]["jvm"]["revision"]="e"*40
            with patch.object(baseline,"verify_active_baseline",return_value=observed):
                with self.assertRaisesRegex(DeployError,"post_v3_auto_baseline_unverified"):
                    planner._rollback_from_registry("bootstrap",runner)

    def test_conflict_cannot_overwrite(self):
        self.run_plan()
        existing = json.loads(self.installed.read_text())
        existing["jvmDigest"] = "sha256:" + "f" * 64
        self.installed.write_text(json.dumps(existing))
        with self.assertRaisesRegex(DeployError, "post_v3_plan_conflict"):
            self.run_plan()
        self.assertEqual(json.loads(self.installed.read_text()), existing)

    def test_rejects_hold_head_and_unhealthy_or_unknown_rollback(self):
        self.hold = "false"
        with self.assertRaisesRegex(DeployError, "hold_not_protected"):
            self.run_plan()
        self.hold, self.head = "true", OLD
        with self.assertRaisesRegex(DeployError, "post_v3_auto_master_changed"):
            self.run_plan()
        self.head = SHA
        self.rows = self.rows.replace("healthy", "unhealthy")
        with self.assertRaisesRegex(DeployError, "post_v3_auto_baseline_invalid"):
            self.run_plan()
        self.rows = self.rows.replace("unhealthy", "healthy").replace(OLD_JVM, JVM)
        with self.assertRaisesRegex(DeployError, "post_v3_auto_baseline_unknown"):
            self.run_plan()
        self.assertFalse(self.installed.exists())


class CheckTransportTests(unittest.TestCase):
    def test_never_calls_install_and_rejects_wrong_image(self):
        import a6_admin_backup_client as client

        source = "/var/backups/odisseu-a6/" + WINDOW + "/data"
        spec = {"sha": SHA, "nodeDigest": NODE, "jvmDigest": JVM}
        receipt = {"mode": "check-only", "valid": True, "holdProtected": True,
                   "windowId": WINDOW, "candidatePlanSha256": "f" * 64, **spec}
        with patch.object(client, "_call", return_value=receipt) as read:
            self.assertEqual(client.automatic_plan_check(source, spec, "dry-proof"), receipt)
            self.assertEqual(read.call_args.args[0], ["--post-v3-auto-plan-check", WINDOW])
            self.assertEqual(json.loads(read.call_args.args[1])["proof"], "dry-proof")
        with patch.object(client, "_call", return_value={**receipt, "nodeDigest": OLD_NODE}):
            with self.assertRaisesRegex(client.ProductionBackupError, "post_v3_auto_check_invalid"):
                client.automatic_plan_check(source, spec, "dry-proof")

    def test_oidc_binding_and_verify_token_head_preserve_exact_mode_and_pin_lineage_head(self):
        admin_head = "c" * 40
        other_head = "d" * 40
        preview = "9" * 64
        header = {"alg": "RS256", "kid": "k1", "typ": "JWT"}

        def make_tok(aud, head_sha):
            claims = {
                "iss": proof.ISSUER, "aud": aud,
                "repository": proof.REPO, "repository_id": POLICY["repositoryId"],
                "ref": proof.REF, "sha": head_sha, "workflow_ref": proof.WORKFLOW, "workflow_sha": head_sha,
                "event_name": "workflow_dispatch", "run_id": "123", "run_attempt": "1",
                "actor_id": POLICY["actorId"], "runner_environment": "github-hosted",
                "nbf": 950, "iat": 950, "exp": 1250,
            }
            body = ".".join(enc(json.dumps(part).encode()) for part in (header, claims))
            return body + "." + enc(b"sig")

        # Modo exact-head preserva domínios originais sem regressão
        self.assertTrue(proof.binding(WINDOW, SHA, JVM, NODE).startswith("urn:odisseu:a6:plan:v1:"))
        self.assertEqual(proof.binding(WINDOW, SHA, JVM, NODE), proof.binding(WINDOW, SHA, JVM, NODE, workflow_head=SHA))
        self.assertTrue(
            proof.binding(WINDOW, SHA, JVM, NODE, preview, check_only=True).startswith(
                "urn:odisseu:a6:plan-with-announcement:v1:check-only:"
            )
        )
        # Modo admin-lineage usa domínio separado vinculado a workflow_head
        lin_aud = proof.binding(WINDOW, SHA, JVM, NODE, preview, workflow_head=admin_head)
        self.assertTrue(lin_aud.startswith("urn:odisseu:a6:plan-lineage-with-announcement:v1:"))
        self.assertNotEqual(lin_aud, proof.binding(WINDOW, SHA, JVM, NODE, preview, workflow_head=other_head))

        tok_exact = make_tok(proof.binding(WINDOW, SHA, JVM, NODE, preview), SHA)
        self.assertEqual(
            proof.verify_token_head(
                tok_exact, WINDOW, SHA, JVM, NODE,
                announcement_preview=preview, now=lambda: 1000,
                fetch=lambda *_: {"keys": [{"kid": "k1", "kty": "RSA"}]},
                signature_check=lambda _k, _m, s: s == b"sig",
            ),
            SHA,
        )
        tok_lin = make_tok(lin_aud, admin_head)
        self.assertEqual(
            proof.verify_token_head(
                tok_lin, WINDOW, SHA, JVM, NODE,
                announcement_preview=preview, now=lambda: 1000,
                fetch=lambda *_: {"keys": [{"kid": "k1", "kty": "RSA"}]},
                signature_check=lambda _k, _m, s: s == b"sig",
            ),
            admin_head,
        )
        # Replay de token admin_head contra other_head ou assinatura inválida é recusado
        with self.assertRaisesRegex(DeployError, "post_v3_auto_proof_invalid"):
            proof.verify(
                tok_lin, WINDOW, SHA, JVM, NODE, POLICY,
                announcement_preview=preview, workflow_head=other_head, now=lambda: 1000,
                fetch=lambda *_: {"keys": [{"kid": "k1", "kty": "RSA"}]},
                signature_check=lambda _k, _m, s: s == b"sig",
            )
        with self.assertRaisesRegex(DeployError, "post_v3_auto_proof_invalid"):
            proof.verify_token_head(
                tok_lin, WINDOW, SHA, JVM, NODE,
                announcement_preview=preview, now=lambda: 1000,
                fetch=lambda *_: {"keys": [{"kid": "k1", "kty": "RSA"}]},
                signature_check=lambda *_: False,
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
