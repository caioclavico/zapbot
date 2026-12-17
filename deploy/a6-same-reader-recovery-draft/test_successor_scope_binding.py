import unittest
from unittest.mock import patch
import environment_acceptance as a
import protected_test_successor_admission as s

class SuccessorScope(unittest.TestCase):
    def test_base_scope_cannot_be_reused_for_successor(self):
        ident="1"*64
        journal=a.enc({"environment":"test","environmentId":ident,"objectId":"2"*64,
                       "definitionSha256":"3"*64,"imageDigest":"4"*64})
        reviews=dict.fromkeys(s.FIXED_REVIEW_FILES,"5"*64)
        proven=dict.fromkeys(s.PROVENANCE,"6"*64)
        x=s.credential_scope(base_generation="a"*64,generation="b"*64,ident=ident,
                             journal=journal,session="c"*64,review_pins=reviews,provenance=proven)
        plan={"baseGeneration":"a"*64,"candidateGeneration":"b"*64,
              "stableBase":proven,"candidate":{"reviews":reviews},"candidateCredentialScopeSha256":a.sha(x)}
        with patch.object(a,"verify_signature"):
            self.assertTrue(s.verify_credential_scope(x,b"sig",b"pub",plan,ident,journal,"c"*64))
            with self.assertRaisesRegex(ValueError,"not-exact-candidate"):
                s.verify_credential_scope(x,b"sig",b"pub",plan,ident,journal,"d"*64)
            with self.assertRaisesRegex(ValueError,"not-exact-candidate"):
                s.verify_credential_scope(x,b"sig",b"pub",plan|{"candidateGeneration":"d"*64},ident,journal,"c"*64)
