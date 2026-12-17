import unittest
import protected_test_successor_measurement as p


class TestSuccessor(unittest.TestCase):
    def test_only_same_device_scope_and_no_qr(self):
        before={"scopeCount":2,"scopeSha256":"a"*64,"waSessionSha256":"b"*64}
        read={"count":2,"scopeSha256":"a"*64,"waSessionSha256":"b"*64,
              "pairingRequired":False,"authenticated":True,"readId":"c"*64}
        other=read|{"readId":"d"*64}
        self.assertEqual(p.same_measurement(before,[read,other])["count"],2)
        for replacements in ({"count":3},{"scopeSha256":"e"*64},{"waSessionSha256":"f"*64},{"pairingRequired":True}):
            with self.assertRaises(ValueError):
                p.same_measurement(before,[read|replacements,other|replacements])
