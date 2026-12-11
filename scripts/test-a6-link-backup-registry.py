"""Read-only link binding; no live keys, shell commands, Docker or signatures."""
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import runpy
import sys
import unittest
from unittest.mock import Mock

from a6_link_backup_registry import BackupBoundConsumer, BackupRegistry, corrected, digest
from a6_post_v3_backup import plan as read_installed_plan, ProductionBackupError
from unittest.mock import patch
import a6_post_v3_backup as backup

class BackupBinding(unittest.TestCase):
    def setUp(self):
        case = runpy.run_path(str(Path(__file__).with_name(
            "test-a6-preparation-corrected-transition.py")))["CorrectedPreparation"]()
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.now = case.now
        a, r, s, retained = case.run_model()
        self.chain = dict(attempt=a, record=r, observed=s, retained=retained, old_lineage=case.old)
        self.seal = {**case.f.plan, **{k: s[k]["image"][7:] for k in ("rollbackNode", "rollbackJvm")}}
        self.req = dict(sha=corrected.v2.SHA, version=corrected.v2.VERSION, ticket="d"*48,
                        issuedAt=self.now-1, expiresAt=self.now+150)
        day = datetime.fromtimestamp(self.req["issuedAt"], timezone.utc).strftime("%Y%m%d")
        self.window = f"odisseu-link-{self.req['sha'][:8]}-{day}-{'d'*16}"
        self.w = s["sourceWindow"]
        self.images = corrected._images()
        self.audit_root = case.root / "audit"
        self.audit_root.mkdir(mode=0o700)
        codes = {}
        from hashlib import sha256
        for name in backup.CODE_FILES:
            data = b'inert-test-code\n'
            (self.audit_root / name).write_bytes(data)
            codes[name] = sha256(data).hexdigest()
        self.plan_root = case.root / "official"
        self.plan_root.mkdir(mode=0o700)
        self.source = dict(protocol="POST_V3_UPGRADE", windowId=self.w, imageSha=self.seal["sha"],
                           nodeDigest="sha256:"+self.seal["node"], jvmDigest=s["jvm"]["image"],
                           rollbackNodeDigest=s["rollbackNode"]["image"],
                           rollbackJvmDigest=s["rollbackJvm"]["image"], rollbackSha=s["rollbackNode"]["revision"],
                           auditCodeSha256=digest(codes), system="odisseu", database="game")
        self.candidate = dict(self.source, windowId=self.window, imageSha=self.req["sha"],
                              nodeDigest=self.images["node"]["dockerId"], jvmDigest=self.images["jvm"]["dockerId"],
                              rollbackNodeDigest=self.source["nodeDigest"], rollbackJvmDigest=self.source["jvmDigest"],
                              rollbackSha=self.source["imageSha"])
        self.write_fixture(self.source)
        self.write_fixture(self.candidate)
        self.read_backup = Mock(side_effect=self.readback)
        self.verifier = Mock(side_effect=case.verify)
        self.reader = BackupRegistry(read_seal=lambda:(deepcopy(self.seal), s["sourcePlanHash"]),
                                     read_chain=lambda:deepcopy(self.chain), read_images=lambda _:deepcopy(self.images),
                                     read_backup=self.read_backup, verify_operator=self.verifier, clock=lambda:self.now)
        self.host = Mock()
        self.host.verify_request.return_value = self.req
        self.host.probe_link_only.return_value = {"baseline":s["sourcePlanHash"]}
        self.host.exact_exchange_already_applied.return_value = False
        self.host.prepare_registered.side_effect = self.render_stage
        self.host.read_sealed_backup_binding.side_effect = lambda _,raw:(json.loads(raw),self.tick)
        self.consumer = BackupBoundConsumer(self.reader,self.host)

    def write_fixture(self, plan):
        p = self.plan_root / (plan["windowId"]+".json")
        p.write_text(json.dumps(plan))
        p.chmod(0o600)

    def readback(self, window):
        # Parse real registry format and verify audit-code hashes. The seam
        # replaces root ownership and live capacity only, never plan validation.
        def private(p, mode=None):
            self.assertIn(p.parent, (self.audit_root,self.plan_root))
            self.assertTrue(p.is_file() and not p.is_symlink())
            if mode is not None:
                self.assertEqual(p.stat().st_mode & 0o777, mode)
        with patch.multiple(backup, PLAN_ROOT=self.plan_root, CODE_ROOT=self.audit_root, _private=private):
            try:
                doc = read_installed_plan(window)
            except AssertionError as exc:
                raise ProductionBackupError("fixture-record-absent") from exc
        return {"operation":"post-v3-preflight","plan":doc,"planSha256":digest(doc),
                "capacity":{"sufficient":True}}

    def render_stage(self, req, plan, pin):
        self.tick = pin
        out = {k:plan[k+"Digest"][7:] for k in ("node","jvm","rollbackNode","rollbackJvm")}
        return json.dumps(dict(out,window=plan["windowId"],sha=req["sha"],launcherSha256="b"*64,
                               preflightSha256="e"*64,validUntil=self.now+900))

    def before(self):
        return {p.name:(p.read_bytes(), p.stat().st_ino) for p in self.plan_root.glob("*.json")}

    def test_exact_roles_and_retry_are_read_only(self):
        files = self.before()
        self.assertEqual(self.consumer.probe_link_only(),self.host.probe_link_only.return_value)
        stage = self.consumer.prepare(object(),self.req)
        self.assertEqual(json.loads(stage)["rollbackNode"],self.source["nodeDigest"][7:])
        self.consumer.receipt(self.req,stage,False)
        self.consumer.receipt(self.req,stage,False)
        self.host.prepare_registered.assert_called_once()
        self.assertEqual(self.host.receipt.call_count,2)
        self.assertEqual(self.before(),files)

    def test_inversion_and_wrong_cache_fail_before_preparation(self):
        for field in ("active","retained","cache"):
            with self.subTest(field=field):
                chain, images = deepcopy(self.chain),deepcopy(self.images)
                if field=="active":
                    self.chain["observed"]["node"]["image"]=self.source["nodeDigest"]
                elif field=="retained":
                    self.chain["old_lineage"][2]["image"]=corrected.IMAGE
                else:
                    self.images["node"]["dockerId"]=corrected.IMAGE
                with self.assertRaises(ValueError):
                    self.consumer.prepare(object(),self.req)
                self.chain,self.images=chain,images
        self.host.prepare_registered.assert_not_called()

    def test_missing_or_diverged_registered_record(self):
        for override in ({"rollbackNodeDigest":corrected.IMAGE},{"system":"other"},{"nodeDigest":corrected.IMAGE}):
            self.write_fixture(dict(self.candidate,**override))
            with self.assertRaisesRegex(ValueError,"target-diverged"):
                self.consumer.prepare(object(),self.req)
        self.write_fixture(dict(self.source, nodeDigest=corrected.IMAGE))
        with self.assertRaisesRegex(ValueError,"source-diverged"):
            self.consumer.prepare(object(),self.req)
        self.write_fixture(self.source)
        (self.plan_root/(self.window+".json")).unlink()
        with self.assertRaises(ProductionBackupError):
            self.consumer.prepare(object(),self.req)
        self.host.prepare_registered.assert_not_called()

    def test_wrong_signature_and_wrong_identity_block(self):
        marker = self.chain["record"]["signature"]
        self.chain["record"]["signature"]="0"*128
        with self.assertRaisesRegex(ValueError,"signature-invalid"):
            self.consumer.prepare(object(),self.req)
        self.chain["record"]["signature"]=marker
        self.verifier.side_effect=lambda *_:False
        with self.assertRaisesRegex(ValueError,"signature-invalid"):
            self.consumer.prepare(object(),self.req)
        self.host.prepare_registered.assert_not_called()

    def test_journal_cannot_bypass_registered_pin_on_retry(self):
        stage = self.consumer.prepare(object(),self.req)
        self.tick="0"*64
        with self.assertRaisesRegex(ValueError,"stage-diverged"):
            self.consumer.receipt(self.req,stage,False)
        self.host.receipt.assert_not_called()

if __name__=="__main__":
    if sys.argv[1:]==["--stage-fixture"]:
        case=BackupBinding()
        try:
            case.setUp()
            case.now = 1800000000
            case.req.update(issuedAt=case.now-5, expiresAt=case.now+200)
            date = datetime.fromtimestamp(case.req["issuedAt"], timezone.utc).strftime("%Y%m%d")
            case.window = "odisseu-link-" + case.req["sha"][:8] + "-" + date + "-"+case.req["ticket"][:16]
            case.candidate["windowId"] = case.window
            case.write_fixture(case.candidate)
            print(case.consumer.prepare(object(),case.req))
        finally:
            case.doCleanups()
    else:
        unittest.main()
