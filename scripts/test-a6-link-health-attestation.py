from copy import deepcopy
from datetime import datetime,timezone
import hashlib
import json
import unittest
from a6_link_health_attestation import BASELINE, EXPECTED_HEALTH, TARGET, policy

class Witness(unittest.TestCase):
    def setUp(self):
        self.at=1800000000
        self.doc={"purpose":"odisseu-isolated-candidate-health-v1",**TARGET,
          "sourcePlanHash":BASELINE,"verified":EXPECTED_HEALTH,
          "operation":"isolated-health-check","productionChanged":False,"checkedAt":self.at}
        self.raw=json.dumps(self.doc).encode()
        self.witness=self.stamp(self.raw,self.at+10)
    def stamp(self,raw,at):
        return [{"verificationResult":{"statement":{"predicateType":"https://slsa.dev/provenance/v1",
            "subject":[{"digest":{"sha256":hashlib.sha256(raw).hexdigest()}}]},
            "verifiedTimestamps":[{"timestamp":datetime.fromtimestamp(at,timezone.utc).isoformat()}]}}]
    def test_exact_signed_bytes_expiry_and_future(self):
        self.assertEqual(policy(self.raw,self.witness,now=self.at+11),self.doc)
        self.assertIsNone(policy(self.raw,self.witness,now=self.at+600))
        self.assertIsNone(policy(self.raw,self.witness,now=self.at-1))
        self.assertIsNone(policy(self.raw+b"\n",self.witness,now=self.at+11))
    def test_hotfix_and_wrong_window_do_not_count_even_if_signed(self):
        for change in ({"sha":"13dc135ad76feba54673ad77c4dd57b08cc653c6"},{"sourcePlanHash":"1"*64},{"productionChanged":0}):
            raw=json.dumps({**self.doc,**change}).encode()
            self.assertIsNone(policy(raw,self.stamp(raw,self.at),now=self.at+11))
    def test_real_timestamp_required(self):
        self.assertIsNone(policy(self.raw,self.stamp(self.raw,self.at-40),now=self.at+11))
        witness=deepcopy(self.witness)
        witness[0]["verificationResult"]["verifiedTimestamps"]=[]
        self.assertIsNone(policy(self.raw,witness,now=self.at+11))

if __name__=="__main__":unittest.main()
