import unittest
import environment_acceptance as a
import protected_test_native_witness_authority as witness
import protected_test_post_pair_baseline as baseline

class NativeWitnessAdmission(unittest.TestCase):
    def test_three_components_cannot_certify_the_unfinished_recovery_lane(self):
        test={"environment":"test","environmentId":"a"*64}
        with self.assertRaisesRegex(ValueError,"official-runtime-proof-sealer-unavailable"):
            witness.require_complete_test_providers({},test["environmentId"],a.enc(test),test)

    def test_qr_history_must_not_change_between_real_reads(self):
        read={"count":5,"scopeSha256":"a"*64,"readId":"b"*64,"authenticated":True,
              "waSessionSha256":"c"*64,"pairingRequired":True}
        with self.assertRaisesRegex(ValueError,"reads-divergent"):
            baseline.accepted_reads([read,read|{"readId":"d"*64,"pairingRequired":False}])
