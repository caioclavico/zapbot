import unittest

import environment_acceptance as a
import environment_build_role_recipes as p


class TestRoleIntent(unittest.TestCase):
    def test_context_shape_and_alias(self):
        journal = b"test-journal"
        u, e = "a" * 64, "b" * 64
        pins = {role: {"configDigest":"sha256:" + x * 64, "manifestDigest":"sha256:" + y * 64,
                        "indexSha256":z * 64} for role, x, y, z in
                [("node", "1", "2", "3"), ("jvm", "4", "5", "6"),
                 ("rollback", "7", "8", "9")]}
        doc = {"kind":"TEST_ORIGIN_OCI_ROLES_V1", "environment":"test",
               "environmentId":u,"enrollmentSha256":e,"originJournalSha256":a.sha(journal),"roles":pins}
        node = pins["node"]["configDigest"]
        self.assertEqual(p.check_statement(doc, u, e, journal, node), pins)
        for changed in ({"environment":"production"}, {"originJournalSha256":"0"*64},
                        {"inventedBuild":True}, {"roles":pins | {"rollback":pins["jvm"]}}):
            with self.assertRaises(ValueError):
                p.check_statement(doc | changed, u, e, journal, node)
        with self.assertRaisesRegex(ValueError, "enrolled-node-divergent"):
            p.check_statement(doc, u, e, journal, pins["jvm"]["configDigest"])
