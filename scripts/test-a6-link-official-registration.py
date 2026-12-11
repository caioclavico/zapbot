"""Only temporary lab records. No live installer, network, signatures or Docker."""
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import runpy
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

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

    def record(self, request, proposed, *, verified_request):
        # Explicit lab-only two-phase model: resolve the existing guarded
        # source and reconcile the two signed transition records before
        # accepting a proposed document into the temporary official format.
        if verified_request != request or request != self.case.req:
            raise ValueError("lab-request-identity")
        c = self.case
        source, source_hash, chain, seal_pin = c.reader._source()
        if c.reader.read_images(request["sha"]) != bind.corrected._images():
            raise ValueError("lab-candidate-images")
        expected = {"protocol":"POST_V3_UPGRADE","windowId":self.window,"imageSha":request["sha"],
                    "rollbackSha":source["imageSha"],"rollbackNodeDigest":source["nodeDigest"],
                    "rollbackJvmDigest":source["jvmDigest"],
                    **{role+"Digest":c.images[role]["dockerId"] for role in ("node","jvm")},
                    **{key:source[key] for key in ("auditCodeSha256","database","system")}}
        if proposed != expected or c.reader._source() != (source,source_hash,chain,seal_pin):
            raise ValueError("lab-backup-record-diverged")
        # This is the real immutable A6 record writer with local fixture
        # permission/readback, NOT production --post-v3-provision-plan.
        def local_permissions(path, mode=None):
            if (path != self.dest or not path.is_file() or path.is_symlink()
                    or path.stat().st_mode & 0o777 != mode):
                raise ValueError("lab-destination")
        with patch.object(post,"_private",side_effect=local_permissions):
            post._write(self.dest,expected)
        return c.reader.preparation(request)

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
            (dict(self.candidate(),rollbackNodeDigest=bind.corrected.IMAGE),"lab-backup-record",None),
            (dict(self.candidate(),system="foreign"),"lab-backup-record",None),
            (self.candidate(),"lab-candidate-images",lambda:c.images["node"].update(dockerId=bind.HOTFIX)),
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
        with self.assertRaisesRegex(ValueError,"lab-request-identity"):
            self.record(c.req,self.candidate(),verified_request={**c.req,"ticket":"e"*48})
        self.assertEqual(c.before(),self.before)


if __name__=="__main__":
    if sys.argv[1:]==["--stage-fixture"]:
        fixture=Registration()
        try:
            fixture.setUp()
            c=fixture.case
            fixture.record(c.req,fixture.candidate(),verified_request=c.req)
            print(c.consumer.prepare(object(),c.req))
        finally:
            fixture.doCleanups()
    else:
        unittest.main()
