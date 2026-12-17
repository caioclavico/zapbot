import unittest

import environment_acceptance as a
import environment_origin_fact_recipes as r
import origin_readback_adapter as docker


class EnrollmentRecipes(unittest.TestCase):
    def setUp(self):
        self.ident, self.gen, self.node, self.image = (c * 64 for c in "abcd")
        self.manifest = {"enrollmentSha256": "e" * 64}
        base = {"environment": "test", "environmentId": self.ident}
        self.row = {"Id": self.node,"Name":"/fixture","Image":"sha256:"+self.image,
                    "State":{"Status":"created","Pid":0},"Config":{}, "Path":"/fixture","Args":[],
                    "NetworkSettings":{"Networks":{}},
                    "HostConfig":{"NetworkMode":"none","Privileged":False},"Mounts":[]}
        plan = base | {"accepted":True,"signedPlanSha256":"f"*64}
        backup = base | {"accepted":True,"restoreIsolated":True,"manifestVerified":True,
                         "receiptSha256":"d"*64,"manifestSha256":"a"*64,"planSha256":a.sha(a.enc(plan))}
        observed = base | {"objectId":self.node,"imageDigest":self.image,"announcerDisabled":True}
        self.attempt = base | {"planSha256":a.sha(a.enc(plan)),"backupSha256":a.sha(a.enc(backup)),
                               "objectId":self.node,"imageDigest":self.image,
                               "definitionSha256":docker.definition_digest(self.row)}
        self.evidence = (plan,backup,observed,self.attempt)

    def render(self):
        return r.render(self.manifest,self.ident,a.enc(self.attempt),self.gen,self.evidence,self.row)

    def test_exact_six_closed_records_bound_to_accepted_journal(self):
        result=self.render()
        self.assertEqual(set(result),r.RECORDS)
        for member,(raw,mode) in result.items():
            self.assertEqual(mode,0o600)
            self.assertIn(a.sha(a.enc(self.attempt)).encode(),raw)
            self.assertIn(self.gen.encode(),raw)
            self.assertNotIn(b"import ",raw)
            self.assertNotIn(b"production",raw)
            self.assertTrue(member.endswith(".py"))
        self.assertIn(self.evidence[1]["receiptSha256"].encode(),result[r.BACKUP][0])
        self.assertIn(b"creationAuthorized': 'no'",result[r.STOPPED_SPEC][0])

    def test_host_or_docker_drift_never_creates_records(self):
        self.row["State"]["Pid"] = 10
        with self.assertRaisesRegex(ValueError,"fact-readback-divergent"):
            self.render()
        self.row["State"]["Pid"] = 0
        self.evidence[1]["environment"]="production"
        with self.assertRaisesRegex(ValueError,"fact-readback-divergent"):
            self.render()

    def test_modified_module_and_foreign_environment_fail_before_use(self):
        env={"environmentId":self.ident,"generation":self.gen}
        fact={"manifestSha256":"a"*64}
        original=r.encode(r.BACKUP,env,fact)
        self.assertEqual(r.verify(original,r.BACKUP,env,fact)["fact"],fact)
        with self.assertRaisesRegex(ValueError,"fact-divergent"):
            r.verify(original+b"import os\n",r.BACKUP,env,fact)
        with self.assertRaisesRegex(ValueError,"fact-divergent"):
            r.verify(original,r.BACKUP,env|{"environmentId":"b"*64},fact)
