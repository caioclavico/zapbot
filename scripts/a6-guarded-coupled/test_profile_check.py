import unittest
from profile_check import ROLES, RELEASE, FORBIDDEN, check_binding

class Binding(unittest.TestCase):
    def setUp(self):
        self.pins = {role:dict(digest="sha256:"+str(i)*64,archiveSha256=str(i+1)*64,
                               releaseSha=RELEASE,buildSha="a"*40,workflowRun=33,artifactId=i)
                     for i,role in enumerate(sorted(ROLES),start=1)}
        self.record=self.pins["candidate"]

    def test_accepts_exact_per_role(self):
        for role, payload in self.pins.items():
            self.assertEqual(check_binding(role,payload,pins=self.pins)["digest"],payload["digest"])

    def test_unbound_default(self):
        with self.assertRaisesRegex(ValueError,"not-enrolled"):
            check_binding("candidate",self.record)

    def test_original_and_lab_oci_denied(self):
        for digest in FORBIDDEN:
            with self.assertRaisesRegex(ValueError,"digest-original"):
                check_binding("candidate",dict(self.record,digest=digest),pins=self.pins)

    def test_missing_denied(self):
        d=dict(self.record); del d["digest"]
        with self.assertRaisesRegex(ValueError,"digest-missing"):
            check_binding("candidate",d,pins=self.pins)

    def test_divergent_and_swapped_roles_denied(self):
        for d in (dict(self.record,digest="sha256:"+"c"*64), self.pins["rollback-variant"],
                  dict(self.record,artifactId=777),dict(self.record,workflowRun=4)):
            with self.assertRaisesRegex(ValueError,"digest-mismatch"):
                check_binding("candidate",d,pins=self.pins)

if __name__=="__main__":
    unittest.main()
