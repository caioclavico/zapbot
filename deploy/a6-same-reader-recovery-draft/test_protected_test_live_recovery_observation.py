import unittest
from types import SimpleNamespace
import protected_test_live_recovery_observation as p


class TestLive(unittest.TestCase):
    def test_fresh_scope_does_not_accept_review_nonce_or_repair(self):
        signed={"scopeCount":2,"scopeSha256":"a"*64,"waSessionSha256":"b"*64,"scopeSession":"c"*64}
        read={"count":2,"scopeSha256":"a"*64,"waSessionSha256":"b"*64,"session":"c"*64,
              "authenticated":True,"pairingRequired":False,"readId":"d"*64}
        second=read|{"readId":"e"*64}
        self.assertEqual(p.fresh_pair([read,second],signed,["f"*64]),[read,second])
        with self.assertRaises(ValueError):
            p.fresh_pair([read,second],signed,["d"*64])
        with self.assertRaises(ValueError):
            p.fresh_pair([read,second|{"pairingRequired":True}],signed,[])
    def test_no_file_absence_alone_substitutes_for_protected_cleaning(self):
        b={"attempt":"a"}
        q="attempt.a.step.start"
        start={"runtime":b,"step":"start"}
        pin={"reserveSha256":p.a.sha(p.a.enc(start)),"filesystem":{"inode":50},"kernelInode":60}
        complete={"filesystem":pin["filesystem"],"replacementPathAbsent":True,
                  "directory":{"device":1,"inode":2,"ctimeNs":3,"ownerUid":0,"ownerGid":1000}}
        records={q+".reserved":start,q+".broker-listening":pin,q+".broker-closed-observed":pin,
                 q+".isolated-retire-confirmed":complete}
        h=SimpleNamespace(get=records.get)
        with self.assertRaises(ValueError): p.transport_marker(h,b)
        records[q+".isolated-retire-reserved"]={"filesystem":pin["filesystem"],"kernelInode":60,
                                                 "observeOnlyIfUncertain":True}
        self.assertEqual(p.transport_marker(h,b),(pin,complete))
