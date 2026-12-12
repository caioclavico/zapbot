"""Regressions for signed Node-only rollback origin, without touching Docker."""
import base64
import hashlib
import hmac
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import a6_post_v3_backup as backup
import a6_post_v3_node_origin as origin
import a6_post_v3_plan as planner
from a6_production_deploy import DeployError


def image(ch):
    return "sha256:" + ch * 64


BASE = dict(protocol="POST_V3_UPGRADE", windowId="gha-42", imageSha="a"*40,
            nodeDigest=image("1"), jvmDigest=image("2"), rollbackSha="b"*40,
            rollbackNodeDigest=image("3"), rollbackJvmDigest=image("4"),
            system="main", database="prod", auditCodeSha256="e"*64)
NEW = image("5")
ORIGIN = dict(baseWindow=BASE["windowId"], basePlanSha256=origin.digest(BASE),
              baseRevision=BASE["imageSha"], baseNodeDigest=BASE["nodeDigest"],
              jvmDigest=BASE["jvmDigest"], nodeDigest=NEW, nodeRevision="c"*40,
              artifactSha256="f"*64, observationSha256="9"*64,
              **{k: BASE[k] for k in ("system", "database", "auditCodeSha256")})


def record(o, sig):
    return origin.canonical(dict(origin=o, operatorSignature=base64.b64encode(sig).decode())) + b"\n"


def fixture_sig(body):
    return hmac.digest(b"throwaway-test-key", body, "sha512")


def verify_fixture(body, sig):
    return hmac.compare_digest(fixture_sig(body), sig)


def create(o):
    return record(o, fixture_sig(origin.DOMAIN + origin.canonical(o)))


def observe(node, jvm=BASE["jvmDigest"]):
    return lambda *a, **kw: SimpleNamespace(returncode=0, stdout=f"{jvm}\ttrue\thealthy\n{node}\ttrue\thealthy\n")


class TestOrigins(unittest.TestCase):
    def verify(self, raw, base=BASE, sig=verify_fixture):
        return origin.verify_record(raw, load_base=lambda _: base, verify_signature=sig)

    def test_exact_operator_bound_origin(self):
        raw = create(ORIGIN)
        self.assertEqual(self.verify(raw), (ORIGIN, hashlib.sha256(raw).hexdigest()))

    def test_wrong_signer_tampering_different_base_and_noncanonical(self):
        raw = create(ORIGIN)
        for data in (record(ORIGIN, b"X"*64),
                     raw.replace(NEW.encode(), image("6").encode()),
                     raw.replace(b'{"operatorSignature"', b'{"junk":0,"operatorSignature"'),
                     raw.replace(b'{"operatorSignature"', b'{ "operatorSignature"'),
                     raw.replace(b'{"operatorSignature"', b'{"origin":{},"operatorSignature"')):
            with self.subTest(data=data[:25]), self.assertRaisesRegex(ValueError, "unverified"):
                self.verify(data)
        for base in ({**BASE, "nodeDigest": NEW}, {**BASE, "database": "other"},
                     {**BASE, "rollbackNodeSha": "a"*40, "rollbackOriginProof": "2"*64}):
            with self.assertRaisesRegex(ValueError, "unverified"):
                self.verify(raw, base=base)
        for o in ({**ORIGIN, "nodeDigest": BASE["jvmDigest"]},
                  {**ORIGIN, "nodeRevision": BASE["imageSha"]},
                  {**ORIGIN, "jvmDigest": image("c")},
                  {**ORIGIN, "artifactSha256": ""}):
            with self.assertRaisesRegex(ValueError, "unverified"):
                self.verify(create(o))

    def test_legacy_has_no_new_dependency_and_wrong_pair_fails(self):
        with patch.object(planner.post, "plan", return_value=BASE), \
             patch.object(planner, "PLAN_ROOT", SimpleNamespace(iterdir=lambda: iter(()))), \
             patch.object(origin, "read_origin") as reader:
            self.assertEqual(planner._rollback_from_registry("gha-42", observe(BASE["nodeDigest"])),
                             (BASE["imageSha"], BASE["jvmDigest"], BASE["nodeDigest"], BASE))
            reader.assert_not_called()
            reader.side_effect=ValueError("not enrolled")
            with self.assertRaisesRegex(DeployError, "baseline_unknown"):
                planner._rollback_from_registry("gha-42", observe(NEW))
            reader.side_effect=None
            reader.return_value=(ORIGIN,"e"*64)
            rev,jvm,node,binding=planner._rollback_from_registry("gha-42",observe(NEW))
            self.assertEqual((rev,jvm,node),(BASE["imageSha"],BASE["jvmDigest"],NEW))
            self.assertEqual(binding["rollbackNodeSha"],ORIGIN["nodeRevision"])
            with self.assertRaisesRegex(DeployError,"baseline_unknown"):
                planner._rollback_from_registry("gha-42",observe(NEW,jvm=image("7")))

    def test_binding_validated_again_on_rollback_and_legacy_proof_unchanged(self):
        binding = dict(rollbackOriginProof="e"*64, rollbackNodeSha=ORIGIN["nodeRevision"])
        plan={**BASE, **binding, "rollbackSha":BASE["imageSha"],
              "rollbackJvmDigest":BASE["jvmDigest"], "rollbackNodeDigest":NEW,
              "nodeDigest":image("6"), "jvmDigest":image("7"), "imageSha":"d"*40}
        read=lambda *_: (ORIGIN,"e"*64)
        for bad in ({**plan,"rollbackOriginProof":"f"*64}, {**plan,"rollbackNodeSha":"e"*40},
                    {**plan,"rollbackJvmDigest":image("8")}, {**plan,"system":"other"}):
            with self.assertRaisesRegex(ValueError,"unverified"):
                origin.validate_plan_binding(bad, lambda _: BASE, read=read)
        origin.validate_plan_binding(plan,lambda _: BASE,read=read)
        labels={plan["nodeDigest"]:plan["imageSha"],plan["jvmDigest"]:plan["imageSha"],
                NEW:ORIGIN["nodeRevision"],BASE["jvmDigest"]:BASE["imageSha"]}
        with tempfile.TemporaryDirectory() as d:
            code=Path(d)/"xp_reconciliation.clj"; code.write_text("lab")
            def run(argv):
                if argv[1]=="run":
                    return hashlib.sha256(code.read_bytes()).hexdigest()
                image_id=argv[-1]
                return json.dumps([{"Id":image_id,"Architecture":"amd64",
                      "Config":{"Labels":{"org.opencontainers.image.revision":labels[image_id],
                                          "io.odisseu.node.base-revision":BASE["imageSha"]}}}])
            with patch.object(origin, "read_origin", side_effect=read), \
                 patch.object(backup, "_run", side_effect=run), patch.object(backup,"CODE_ROOT",Path(d)):
                backup.verify_images(plan)
                labels[NEW]=BASE["imageSha"]
                with self.assertRaisesRegex(backup.ProductionBackupError,"image_mismatch"):
                    backup.verify_images(plan)


if __name__ == "__main__":
    unittest.main(verbosity=2)
