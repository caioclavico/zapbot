from copy import deepcopy
import unittest

from a6_link_preparation_reporter import run

class SiteReport(unittest.TestCase):
    def setUp(self):
        self.plan=dict(window="the-current-hotfix",sha="a"*40,node="b"*64,jvm="c"*64)
        self.hash="d"*64
        self.clock=200
        self.out=[]
        self.block=[]
        self.cached=None
        self.pin=lambda:(deepcopy(self.plan),self.hash)
    def post(self,payload):
        self.out.append(payload)
        return {"recorded":True,"deployStarted":False}
    def verify(self,*,expected_plan):
        self.assertEqual(expected_plan,self.plan)
        return {"scope":"preparation-only","state":"blocked" if self.block else "baseline-verified",
            "blocked":self.block,"deployStarted":False}
    def wait(self,n):self.clock+=n
    def run_once(self):
        return run(self.pin,self.verify,self.post,lambda:self.clock,self.wait,
                   lambda:self.cached,lambda c:setattr(self,"cached",c))
    def test_first_run_reports_preparing_then_prepared(self):
        self.assertEqual(self.run_once(),"prepared")
        self.assertEqual([p["state"] for p in self.out],["preparing","prepared"])
        self.assertEqual(self.out[1]["verified"]["jvm"],{"digest":"sha256:"+self.plan["jvm"],"health":"healthy"})
        self.assertFalse(self.out[1]["deployStarted"])
        self.assertLess(self.out[0]["checkedAt"],self.out[1]["checkedAt"])
    def test_recent_proof_renewal_does_not_flash_preparing(self):
        self.cached={"planHash":self.hash,"checkedAt":180}
        self.run_once()
        self.assertEqual([p["state"] for p in self.out],["prepared"])
    def test_orphan_or_health_failure_is_explicit_and_never_prepared(self):
        for reason in ("previous_container_exists","health_mismatch","window_in_progress","hold_unverified"):
            self.out=[];self.block=[reason];self.cached=None
            self.assertEqual(self.run_once(),"blocked")
            self.assertEqual(self.out[-1]["reason"],reason)
            self.assertIsNone(self.out[-1]["verified"])
    def test_plan_changes_end_without_success(self):
        def drift(**kwargs):
            proof=self.verify(**kwargs);self.hash="e"*64;return proof
        with self.assertRaisesRegex(ValueError,"current-plan-changed"):
            run(self.pin,drift,self.post,lambda:self.clock,self.wait)
        self.assertEqual([p["state"] for p in self.out],["preparing"])
    def test_forged_probe_values_do_not_turn_green(self):
        run(self.pin,lambda **_:{"state":"baseline-verified","deployStarted":True},
            self.post,lambda:self.clock,self.wait)
        self.assertEqual(self.out[-1]["state"],"blocked")

if __name__=="__main__":unittest.main()
