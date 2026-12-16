import unittest
from unittest.mock import Mock,patch
import environment_acceptance as a
import protected_test_recovery_proof_sealer as sealer
import protected_test_dispatch_proof_readback as readback
import same_node_dispatcher as d

class ProofV2(unittest.TestCase):
    def fixture(self):
        b={k:"a"*64 for k in ("objectId","environmentId","generation","journalSha256","definitionSha256",
                             "scopeSha256","waSessionSha256")}
        b.update(attempt="1"*63+"2",session="3"*64,environment="test",scopeCount=9,
                 boot="aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
        fact={k:"7"*64 for k in ("originalSha256","renewalSha256","receiptsSha256",
                                  "registrationSha256","ownedRetirementSha256")}
        fact.update(binding=b,renewalReadIds=["8"*64,"9"*64])
        rounds=[{"authenticated":True,"session":b["session"],"scopeSha256":b["scopeSha256"],
                 "count":9,"waSessionSha256":b["waSessionSha256"],"pairingRequired":False,
                 "readId":x*64} for x in "45"]
        return fact,rounds

    def test_full_attempt_is_kept_and_truncated_or_different_suffix_refused(self):
        f,r=self.fixture()
        attempt=f["binding"]["attempt"]
        proof=sealer.build_proof(attempt,f,r)
        self.assertEqual(proof["binding"]["attempt"],attempt)
        for bad in (attempt[:48],attempt[:-1]+"4"):
            with self.assertRaisesRegex(ValueError,"exact-dispatch-attempt"):
                sealer.build_proof(bad,f,r)

    def test_scope_device_or_replayed_rounds_refused(self):
        f,r=self.fixture()
        attempt=f["binding"]["attempt"]
        for field,val in (("waSessionSha256","6"*64),("readId","8"*64),("pairingRequired",True)):
            with self.assertRaises(ValueError):
                sealer.build_proof(attempt,f,[r[0]|{field:val},r[1]])

    def test_current_consumer_refuses_retired_session(self):
        f,r=self.fixture()
        b=f["binding"]
        proof=sealer.build_proof(b["attempt"],f,r)
        seal={"kind":sealer.SEAL_KIND,"attempt":b["attempt"],"session":b["session"],
              "generation":b["generation"],"boot":b["boot"],"proofSha256":a.sha(a.enc(proof))}
        self.assertTrue(sealer.checked_current(b["attempt"],proof,seal,f))
        with self.assertRaisesRegex(ValueError,"absent-divergent-or-retired"):
            sealer.checked_current(b["attempt"],proof,seal,f|{"binding":b|{"session":"6"*64}})

    def test_truncated_identifier_never_opens_book(self):
        book=Mock(locked=True)
        with patch.object(readback.os,"geteuid",return_value=0):
            with self.assertRaisesRegex(ValueError,"exact-attempt-required"):
                readback.verified_attempt(book,"1"*48,b"test-issuer")
            book.get.assert_not_called()
