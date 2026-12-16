import unittest
import environment_acceptance as a
import protected_test_native_witness_authority as w


class RecoveryProofAdmission(unittest.TestCase):
    def test_missing_real_proof_issuer_blocks_registration(self):
        test={"environment":"test","environmentId":"a"*64}
        with self.assertRaisesRegex(ValueError,"official-runtime-proof-sealer-unavailable"):
            w.require_complete_test_providers({},test["environmentId"],a.enc(test),test)
