"""Signer and transport markers only: no Ed25519 sign, socket, Docker, or network."""
import argparse
import base64
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import unittest

import a6_link_executor_readiness as readiness
import a6_node_authorization_ec0c73e as candidate
import a6_preparation_readiness_publisher as publish

NOW = 1796945030
WINDOW = "odisseu-hotfix-13dc135-20261209"
PLAN_HASH = "196ee7a6a0a7143551b37183672d19f90c6bf70d40760f3a24f243abb5d28fbb"
HEALTH = json.dumps({"sourceWindow": WINDOW, "sourcePlanHash": PLAN_HASH, "checkedAt": NOW - 11}).encode()
BUNDLE = b"lab-only; not a Sigstore signature"


def marker(message, actor=34):
    return bytes([actor]) + hashlib.sha256(message).digest() + bytes(31)


def run(health=HEALTH, bundle=BUNDLE, **overrides):
    plan = {"window": WINDOW, "sha": "1" * 40, "node": "2" * 64, "jvm": "3" * 64}
    images = {s: {"dockerId": d, "digest": d} for s, d in candidate._digests().items()}
    checks = []
    packets = []
    def verify_health(raw, evidence, **kw):
        return raw == health and evidence == bundle and kw["now"] == NOW
    class Host:
        def probe_link_only(self):
            checks.append(True)
            return {"baseline": PLAN_HASH, "imagePreparer": True,
                    "backupRegistrar": True, "announcementScope": True}
    def observe(sha):
        if sha != candidate.SHA:
            raise AssertionError("unexpected candidate")
        return deepcopy(images)
    def read(**_):
        return readiness.candidate_readiness_ec0c73e(
            host=Host(), read_plan=lambda: (deepcopy(plan), PLAN_HASH),
            read_images=overrides.get("images", observe), clock=lambda: NOW)
    def auth(raw, env):
        expected = "\n".join(("odisseu-link-vm-transport-v1", "POST " + publish.PATH,
                              publish.panel.RUNNER, str(NOW), "2" * 48,
                              hashlib.sha256(raw).hexdigest(), "")).encode("ascii")
        return (env["path"] == publish.PATH and env["method"] == "POST"
                and env["body"] == raw and env["runner"] == publish.panel.RUNNER
                and base64.urlsafe_b64decode(env["signature"] + "==") == marker(expected))
    def capture(body, headers):
        packets.append({"now": NOW, "body": base64.b64encode(body).decode(), "headers": headers})
        return True
    args = dict(transaction="fixture", health_raw=health, health_bundle=bundle, sign=marker,
                clock=lambda: NOW, nonce=lambda: "2" * 48, read=read,
                authenticate=auth, verify_health=verify_health, deliver=capture)
    args.update({k:v for k,v in overrides.items() if k != "images"})
    result = publish._publish(**args)
    return result, checks, packets


class Publisher(unittest.TestCase):
    def reject(self, **overrides):
        sent = []
        with self.assertRaises(ValueError):
            run(**overrides, deliver=lambda *args: sent.append(args))
        self.assertEqual(sent, [])

    def test_receipt_carries_exact_proof_and_probe_is_read_twice(self):
        result, checks, packets = run()
        self.assertEqual(checks, [True, True])
        self.assertTrue(result["recorded"])
        self.assertEqual(result["expiresAt"] - result["checkedAt"], 35)
        self.assertEqual(len(packets), 1)
        data = json.loads(base64.b64decode(packets[0]["body"]))
        self.assertEqual(data["readiness"]["healthSha256"], hashlib.sha256(HEALTH).hexdigest())
        self.assertEqual(data["proof"], {"receipt": publish._b64(HEALTH), "bundle": publish._b64(BUNDLE)})
        self.assertNotIn("groups", str(data["readiness"]))

    def test_wrong_signer_nonce_image_and_health_stop_before_transport(self):
        self.reject(sign=lambda message: marker(message, 17))
        self.reject(sign=lambda message: marker(message, 51))
        self.reject(nonce=lambda: "not-a-nonce")
        self.reject(images=lambda sha: {})
        ids = candidate._digests()
        self.reject(images=lambda sha: {s: {"dockerId": d, "digest": ids["jvm"]} for s, d in ids.items()})
        self.reject(verify_health=lambda *a, **k: False)

    def test_time_drift_and_ack_fail_closed(self):
        times = iter((NOW, NOW, NOW + 35))
        self.reject(clock=lambda: next(times))
        with self.assertRaisesRegex(ValueError, "not-recorded"):
            run(deliver=lambda *a: False)

    def test_official_image_readback_checks_both_refs_and_exact_revision(self):
        from types import SimpleNamespace
        from a6_preparation_post_readiness import observe_candidate_images
        from a6_production_deploy import image_tag
        pins=candidate._digests()
        rows=[{"Id":d,"Architecture":"amd64","RepoTags":[image_tag(role,candidate.SHA)],
               "Config":{"Labels":{"org.opencontainers.image.revision":candidate.SHA}}}
              for role,d in pins.items()
              for _ in range(2)]
        def read(args):
            self.assertEqual(args,["docker","image","inspect",*[ref for role,d in pins.items() for ref in (image_tag(role,candidate.SHA),d)]])
            return SimpleNamespace(returncode=0,stdout=json.dumps(rows))
        self.assertEqual(observe_candidate_images(candidate.SHA,read),
                         {s:{"dockerId":d,"digest":d} for s,d in pins.items()})
        for field,value in (("Id","sha256:"+"0"*64),("RepoTags",[]),("Architecture","arm64"),
                            ("Config",{"Labels":{"org.opencontainers.image.revision":candidate.SHA+"suffix"}})):
            bad=deepcopy(rows)
            bad[0][field]=value
            with self.assertRaises(ValueError):
                observe_candidate_images(candidate.SHA,lambda args:SimpleNamespace(returncode=0,stdout=json.dumps(bad)))
        with self.assertRaises(ValueError):
            observe_candidate_images(candidate.SHA,lambda args:SimpleNamespace(returncode=1,stdout="[]"))

    def test_http_delivery_refuses_redirects_and_checks_ack(self):
        from unittest.mock import patch, MagicMock
        expected = publish.panel.ORIGIN + publish.PATH
        with patch.object(publish.request, "build_opener") as ctor:
            opener = ctor.return_value
            res = MagicMock(status=200)
            res.geturl.return_value = expected
            res.read.return_value = b'{"recorded":true,"deployStarted":false}'
            opener.open.return_value.__enter__.return_value = res
            self.assertTrue(publish._send(b"fixture", {}, "fake-bearer"))
            request = opener.open.call_args.args[0]
            self.assertEqual((request.get_method(), request.full_url, request.data), ("POST", expected, b"fixture"))
            res.geturl.return_value = "https://elsewhere.invalid"
            with self.assertRaises(ValueError):
                publish._send(b"fixture", {}, "fake-bearer")
        with self.assertRaises(publish.error.HTTPError):
            publish.RefuseRedirect().redirect_request(request, None, 307, "", {}, "https://elsewhere.invalid")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--panel-fixture", nargs=2, metavar=("HISTORICAL_RECEIPT", "HISTORICAL_BUNDLE"))
    args = parser.parse_args()
    if args.panel_fixture:
        _, checks, packets = run(*(Path(p).read_bytes() for p in args.panel_fixture))
        assert checks == [True, True] and len(packets) == 1
        print(json.dumps(packets[0]))
    else:
        unittest.main()
