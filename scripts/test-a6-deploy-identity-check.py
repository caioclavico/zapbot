import base64
import json
from pathlib import Path
import unittest

import a6_deploy_identity_check as check
import a6_plan_oidc as plan

SHA = "a" * 40
OLD = "b" * 40
NODE = "sha256:" + "1"*64
JVM = "sha256:" + "2"*64
FIELDS = {"run_id": "123", "sha": SHA, "repository_id": "1317446134", "actor_id": "367771298"}
JWT = {
    "iss": check.ISSUER, "aud": check.audience("123", SHA),
    "repository": check.REPO, "repository_id": "1317446134",
    "ref": check.REF, "sha": SHA, "workflow_ref": check.WORKFLOW, "workflow_sha": SHA,
    "event_name": "workflow_dispatch", "run_id": "123", "run_attempt": "1",
    "actor_id": "367771298", "runner_environment": "github-hosted",
    "iat": 1000, "nbf": 1000, "exp": 1300,
}


def token(**kw):
    enc = lambda b: base64.urlsafe_b64encode(b).decode().rstrip("=")
    return ".".join([enc(b'{"kid":"one","alg":"RS256"}'),
                     enc(json.dumps(JWT | kw).encode()), enc(b"opaque test signature")])


def fetch(url, *_):
    if url.endswith("/jwks"):
        return {"keys": [{"kid": "one", "kty": "RSA", "use": "sig"}]}
    if url.endswith("/git/ref/heads/master"):
        return {"ref": check.REF, "object": {"sha": SHA, "type": "commit"}}
    raise AssertionError(url)


class Check(unittest.TestCase):
    def v(self, tok, **kw):
        return check.verify(tok, **FIELDS, **({"now": lambda: 1200, "fetch": fetch,
                                             "signature_check": lambda *_: True} | kw))

    def test_positive(self):
        self.assertTrue(self.v(token()))

    def test_reject_binding_divergence(self):
        for field, val in {"actor_id": "2", "repository_id": "2", "repository": "other/repo",
                           "ref": "refs/heads/dev", "workflow_ref": plan.WORKFLOW,
                           "sha": OLD, "workflow_sha": OLD, "run_id": "9", "run_attempt": "2",
                           "event_name": "push", "runner_environment": "self-hosted",
                           "aud": plan.binding("gha-123", SHA, JVM, NODE)}.items():
            with self.subTest(field=field):
                self.assertFalse(self.v(token(**{field: val})))

    def test_reject_wrong_signature_and_expiry(self):
        self.assertFalse(self.v(token(), signature_check=lambda *_: False))
        self.assertFalse(self.v(token(), now=lambda: 1300))
        self.assertFalse(self.v("malformed"))
        self.assertFalse(self.v("a" * (check.LIMIT + 1)))

    def test_reject_changed_master_and_outage(self):
        def changed(url, *args):
            response = fetch(url, *args)
            if "object" in response:
                response["object"]["sha"] = OLD
            return response

        self.assertFalse(self.v(token(), fetch=changed))
        def offline(*_):
            raise OSError()
        self.assertFalse(self.v(token(), fetch=offline))

    def test_existing_plan_verifier_rejects_check_even_with_plan_audience(self):
        policy = {"repositoryId": FIELDS["repository_id"], "actorId": FIELDS["actor_id"]}
        for t in (token(), token(aud=plan.binding("gha-123", SHA, JVM, NODE))):
            with self.assertRaises(plan.DeployError):
                plan.verify(t, "gha-123", SHA, JVM, NODE, policy, now=lambda: 1200, fetch=fetch,
                            signature_check=lambda *_: True)

    def test_separate_workflow_has_no_deploy_authority(self):
        src = (Path(__file__).resolve().parent.parent / ".github/workflows/a6-deploy-identity-check.yml").read_text()
        for s in ("workflow_dispatch:", "refs/heads/master", "ODISSEU_PRODUCTION_DEPLOY_HOLD == 'true'",
                  "github.triggering_actor", "github.run_attempt == 1", "id-token: write",
                  "ODISSEU_A6_IDENTITY_CHECK_ENABLED == 'true'",
                  'test "$(git rev-parse HEAD)" = "$APPROVED_SHA"', "--runner"):
            self.assertIn(s, src)
        for s in ("push:", "pull_request:", "secrets.", "google-github-actions", "gcloud",
                  "actions: write", "contents: write", "upload-artifact", "--cutover"):
            self.assertNotIn(s, src)


if __name__ == "__main__":
    unittest.main()
