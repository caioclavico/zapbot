import copy
from types import SimpleNamespace
import unittest

from a6_link_canonical_host import CanonicalHostAdapter
from a6_link_executor_readiness import PINS, SHA, report_candidate_readiness
from a6_post_v3_backup import digest


class CanonicalHostTests(unittest.TestCase):
    def setUp(self):
        self.source = {"window":"fixture-done-window","sha":"a"*40,"node":"1"*64,"jvm":"2"*64}
        self.pin = "b"*64
        self.adapter_read = lambda: (dict(self.source), self.pin)
        self.groups = ["12345@g.us", "67890@g.us"]
        self.result = {"state":"baseline-verified","scope":"preparation-only","deployStarted":False,"blocked":[],
                       "rollback_preserved":{"node":{"image":"sha256:"+"3"*64},"jvm":{"image":"sha256:"+"4"*64}}}
        self.images = {s:{"dockerId":p,"digest":p} for s,p in PINS.items()}
        p = {"windowId":self.source["window"],"imageSha":self.source["sha"],"nodeDigest":"sha256:"+"1"*64,
             "jvmDigest":"sha256:"+"2"*64,"rollbackNodeDigest":"sha256:"+"3"*64,"rollbackJvmDigest":"sha256:"+"4"*64}
        self.backup = {"operation":"post-v3-preflight","plan":p,"planSha256":digest(p),"capacity":{"sufficient":True}}
        self.posts = []

    def adapter(self, group_reader=True):
        return CanonicalHostAdapter(read_plan=self.adapter_read, official_preflight=lambda **k:copy.deepcopy(self.result),
            read_images=lambda sha:copy.deepcopy(self.images), read_backup=lambda window:copy.deepcopy(self.backup),
            read_active_groups=(lambda:copy.deepcopy(self.groups)) if group_reader is True else group_reader)

    def report(self, host):
        def call(op, body):
            self.posts.append((op,body))
            return True
        return report_candidate_readiness(SimpleNamespace(call=call),host=host,read_plan=self.adapter_read,
                                           read_images=lambda sha:self.images,clock=lambda:1800000000)

    def test_without_adapter_never_publishes(self):
        def missing():
            raise ValueError("canonical-host-adapter-not-enrolled")
        with self.assertRaisesRegex(ValueError, "not-enrolled"):
            self.report(SimpleNamespace(probe_link_only=missing))
        self.assertEqual(self.posts, [])

    def test_valid_adapter_publishes_one_readiness_receipt_without_group_ids(self):
        r = self.report(self.adapter())
        self.assertEqual(self.posts, [("executor-readiness",r)])
        self.assertEqual(r["sha"], SHA)
        self.assertEqual(r["expiresAt"] - r["checkedAt"], 35)
        self.assertNotIn(self.groups[0], str(r))
        self.assertIs(r["deployStarted"], False)

    def test_without_authoritative_scope_never_publishes(self):
        with self.assertRaisesRegex(ValueError, "scope-provider-unavailable"):
            self.report(self.adapter(None))
        self.assertEqual(self.posts, [])

    def test_scope_invalid_or_changes_never_publishes(self):
        self.groups = ["12345@g.us", "12345@g.us"]
        with self.assertRaisesRegex(ValueError, "scope-not-verified"):
            self.report(self.adapter())
        docs = iter([["12345@g.us"], ["23456@g.us"]])
        with self.assertRaisesRegex(ValueError, "scope-drift"):
            self.report(self.adapter(lambda:next(docs)))
        self.assertEqual(self.posts, [])

    def test_backup_drift_even_with_valid_new_digest_never_publishes(self):
        self.backup["plan"]["rollbackNodeDigest"] = "sha256:" + "8"*64
        self.backup["planSha256"] = digest(self.backup["plan"])
        with self.assertRaisesRegex(ValueError, "backup-registration-drift"):
            self.report(self.adapter())
        self.assertEqual(self.posts, [])

    def test_no_capacity_or_canonical_lock_no_receipt(self):
        self.backup["capacity"]["sufficient"] = False
        with self.assertRaisesRegex(ValueError, "backup-registration-not-verified"):
            self.report(self.adapter())
        self.result["blocked"] = ["window_in_progress"]
        with self.assertRaisesRegex(ValueError, "source-not-verified"):
            self.report(self.adapter())
        self.assertEqual(self.posts, [])


if __name__ == "__main__":
    unittest.main()
