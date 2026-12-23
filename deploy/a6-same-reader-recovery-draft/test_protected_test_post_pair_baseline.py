import unittest
import protected_test_post_pair_baseline as p


class TestPostPair(unittest.TestCase):
    def test_fresh_authenticated_reads_same_scope_and_device(self):
        a={"count":7,"scopeSha256":"a"*64,"readId":"b"*64,"authenticated":True,
           "waSessionSha256":"c"*64,"pairingRequired":True}
        b=a|{"readId":"d"*64}
        self.assertEqual(p.accepted_reads([a,b]),
            {"count":7,"scopeSha256":"a"*64,"waSessionSha256":"c"*64})
        for alt in (a, b|{"waSessionSha256":"e"*64}, b|{"count":8},
                    b|{"pairingRequired":False},b|{"authenticated":False},
                    b|{"groups":[]}):
            with self.assertRaisesRegex(ValueError,"reads-divergent"):
                p.accepted_reads([a,alt])
