"""Only temporary lab records. No live installer, network, signatures or Docker."""
from copy import deepcopy
from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import runpy
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from a6_link_retained_socket_fixture import readings

import a6_link_backup_registry as bind
import a6_post_v3_backup as post
import a6_post_v3_plan as official


class Registration(unittest.TestCase):
    def setUp(self):
        fixture = Path(__file__).with_name("test-a6-link-backup-registry.py")
        self.case = runpy.run_path(str(fixture))["BackupBinding"]()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.case.now = 1800000000
        self.case.req.update(issuedAt=self.case.now - 5, expiresAt=self.case.now + 200)
        date = datetime.fromtimestamp(self.case.req["issuedAt"], timezone.utc).strftime("%Y%m%d")
        self.window = f"odisseu-link-{bind.corrected.v2.SHA[:8]}-{date}-" + self.case.req["ticket"][:16]
        self.dest = self.case.plan_root / (self.window + ".json")
        seeded = self.case.plan_root / (self.case.window + ".json")
        seeded.unlink()
        self.before = self.case.before()
        self.assertNotIn(self.dest.name, self.before)
        self.locked = True
        self.capacity = True

    def record(self, request, proposed, *, verified_request):
        @contextmanager
        def held():
            yield lambda:self.locked
        c = self.case
        def audit(document):
            with patch.object(post,"CODE_ROOT",c.audit_root), \
                 patch.object(official,"_private",side_effect=lambda path: self.assertEqual(path.parent,c.audit_root)):
                official._verify_audit_code(document)
            return True
        return official.install_retained_registration_lab(directory=c.plan_root, registry=c.reader, envelope=object(),
                         request=request, proposed=proposed, verify_request=lambda _:verified_request,
                         verify_audit_code=audit, verify_capacity=lambda:self.capacity, official_lock=held)

    def candidate(self):
        return {**self.case.candidate,"windowId":self.window}

    def test_new_official_format_readback_preserves_old_plan_and_replays_once(self):
        c=self.case
        proposed=self.candidate()
        self.assertNotEqual(proposed, c.source)
        first=self.record(c.req,proposed,verified_request=deepcopy(c.req))
        after=c.before()
        self.assertEqual(after[self.dest.name][0],post.canonical(proposed)+b"\n")
        self.assertEqual(set(after)-set(self.before),{self.dest.name})
        self.assertEqual({k:after[k] for k in self.before},self.before)
        self.assertEqual(self.record(c.req,proposed,verified_request=deepcopy(c.req)),first)
        self.assertEqual(c.before(),after)
        self.assertEqual(json.loads(c.consumer.prepare(object(),c.req))["rollbackNode"],
                         bind.HOTFIX[7:])

    def test_legacy_official_guard_still_refuses_correct_mixed_inventory(self):
        def inspect(*_,**__):
            return SimpleNamespace(returncode=0,stdout=(
                f"{bind.JVM}\ttrue\thealthy\n{bind.corrected.IMAGE}\ttrue\thealthy\n"))
        incoming = self.case.plan_root.parent / "incoming"
        incoming.mkdir(mode=0o700)
        doc = incoming / self.dest.name
        doc.write_bytes(post.canonical(self.candidate()) + b"\n")
        doc.chmod(0o600)
        def fixture_permissions(path, mode=None):
            self.assertEqual(path, path.resolve())
            self.assertFalse(path.is_symlink())
            if mode is not None:
                self.assertEqual(path.stat().st_mode & 0o777, mode)
        with patch.object(official.os,"geteuid",return_value=0), \
             patch.object(official,"_private",side_effect=fixture_permissions), \
             patch.object(official,"_verify_audit_code"), patch.object(post,"verify_images"), \
             patch.object(official,"_capacity") as capacity:
            with self.assertRaisesRegex(official.DeployError,"post_v3_source_image_mismatch"):
                official.install(self.window,source_root=incoming,plan_root=self.case.plan_root,runner=inspect)
            capacity.assert_not_called()
        self.assertEqual(self.case.before(),self.before)

    def test_refuses_inversion_wrong_record_image_signature_and_identity_before_write(self):
        c=self.case
        cases=(
            (dict(self.candidate(),rollbackNodeDigest=bind.corrected.IMAGE),"lab-provision-record",None),
            (dict(self.candidate(),system="foreign"),"lab-provision-record",None),
            (self.candidate(),"lab-provision-images",lambda:c.images["node"].update(dockerId=bind.HOTFIX)),
            (self.candidate(),"signature-invalid",lambda:c.chain["record"].update(signature="0"*128)),
            (self.candidate(),"roles-diverged",lambda:c.chain["observed"]["node"].update(image=bind.HOTFIX)),
        )
        for doc,reason,alter in cases:
            with self.subTest(reason=reason):
                snap=[deepcopy(c.images),deepcopy(c.chain)]
                if alter:
                    alter()
                with self.assertRaisesRegex(ValueError,reason):
                    self.record(c.req,doc,verified_request=c.req)
                self.assertEqual(c.before(),self.before)
                c.images,c.chain=snap
        with self.assertRaisesRegex(ValueError,"lab-provision-identity"):
            self.record(c.req,self.candidate(),verified_request={**c.req,"ticket":"e"*48})
        self.assertEqual(c.before(),self.before)

    def test_response_lost_after_durable_write_reuses_the_same_inode(self):
        c=self.case
        with patch.object(c.reader,"preparation",side_effect=TimeoutError("fixture-response-lost")):
            with self.assertRaises(TimeoutError):
                self.record(c.req,self.candidate(),verified_request=c.req)
        after=c.before()
        self.assertIn(self.dest.name,after)
        self.assertEqual({k:after[k] for k in self.before},self.before)
        doc,pin=self.record(c.req,self.candidate(),verified_request=c.req)
        self.assertEqual(pin,post.digest(doc))
        self.assertEqual(c.before(),after)

    def test_lock_capacity_and_conflicting_registration_fail_without_write(self):
        c=self.case
        self.locked=False
        with self.assertRaisesRegex(ValueError,"lab-provision-lock"):
            self.record(c.req,self.candidate(),verified_request=c.req)
        self.locked=True
        self.capacity=False
        with self.assertRaisesRegex(ValueError,"lab-provision-capacity"):
            self.record(c.req,self.candidate(),verified_request=c.req)
        self.assertEqual(c.before(),self.before)
        self.capacity=True
        c.write_fixture(dict(self.candidate(),rollbackNodeDigest=bind.corrected.IMAGE))
        conflict=c.before()
        with self.assertRaisesRegex(ValueError,"target-diverged"):
            self.record(c.req,self.candidate(),verified_request=c.req)
        self.assertEqual(c.before(),conflict)

    def test_rejects_noncanonical_retry_and_expired_request(self):
        c = self.case
        with self.assertRaisesRegex(ValueError, "lab-provision-request"):
            expired = {**c.req, "expiresAt": c.now}
            self.record(expired, self.candidate(), verified_request=expired)
        self.assertEqual(c.before(), self.before)
        doc = self.candidate()
        self.record(c.req, doc, verified_request=c.req)
        self.dest.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
        before_retry = c.before()
        with self.assertRaisesRegex(ValueError, "lab-provision-noncanonical"):
            self.record(c.req, doc, verified_request=c.req)
        self.assertEqual(c.before(), before_retry)

    def test_alternate_entry_rejects_nonisolated_path_before_adapters(self):
        with self.assertRaisesRegex(ValueError, "lab-provision-path"):
            official.install_retained_registration_lab(
                directory=official.PLAN_ROOT, registry=None, envelope=None,
                request=None, proposed=None, verify_request=None,
                verify_audit_code=None, verify_capacity=None, official_lock=None,
            )

    def test_real_unix_data_path_rejects_wrong_key_and_scope_drift(self):
        self.assertTrue(readings(self.case))
        self.assertFalse(readings(self.case, ("same","alternate")))
        with self.assertRaisesRegex(ValueError,"scope-provider-unavailable"):
            readings(self.case,bad_key=True)
        self.assertEqual(self.case.before(),self.before)


if __name__=="__main__":
    if sys.argv[1:]==["--stage-fixture"]:
        fixture=Registration()
        try:
            fixture.setUp()
            c=fixture.case
            if not readings(c):
                raise ValueError("fixture-scope-drift")
            fixture.record(c.req,fixture.candidate(),verified_request=c.req)
            print(c.consumer.prepare(object(),c.req))
        finally:
            fixture.doCleanups()
    else:
        unittest.main()
