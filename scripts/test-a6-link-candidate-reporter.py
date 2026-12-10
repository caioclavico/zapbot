import base64
import copy
import json
from pathlib import Path
import subprocess
import sys
import unittest
from a6_link_candidate_reporter import TARGET, EXPECTED_HEALTH, evaluate, isolated_health

def packed(b):
    return base64.urlsafe_b64encode(b).decode().rstrip("=")

class Receipt(unittest.TestCase):
    def setUp(self):
        self.plan=dict(window="current-hotfix",sha="1"*40,node="2"*64,jvm="3"*64)
        self.pin="4"*64
        self.log=[]
        self.t=1000
        self.check={"scope":"preparation-only","state":"baseline-verified","blocked":[],"deployStarted":False}
    def prepare(self,**kw):
        def post(doc):
            self.log.append(doc)
            return {"recorded":True,"deployStarted":False}
        def wait(delay):
            self.t+=delay
        return evaluate(**{**dict(read_current=lambda:(copy.copy(self.plan),self.pin),
            validate=lambda **_:self.check,ci_verified=lambda sha:sha==TARGET["sha"],
            prepared_images=lambda:True,health=lambda _:EXPECTED_HEALTH,post=post,clock=lambda:self.t,sleep=wait),**kw})
    def test_import_under_the_systemd_isolation_flags(self):
        source=str(Path(__file__).resolve().with_name('a6_link_candidate_reporter.py'))
        subprocess.run([sys.executable,'-I','-B','-c',
            'import runpy,sys; runpy.run_path(sys.argv[1],run_name="fixture")',source],check=True)
    def test_positive_is_candidate_receipt_not_hotfix(self):
        self.assertEqual(self.prepare(),"prepared")
        self.assertEqual([x["state"] for x in self.log],["preparing","prepared"])
        r=self.log[-1]
        self.assertEqual({k:r[k] for k in TARGET},TARGET)
        self.assertEqual(r["sourcePlanHash"],self.pin)
        self.assertEqual(r["verified"],EXPECTED_HEALTH)
        self.assertFalse(r["deployStarted"])
    def test_health_absent_or_hotfix_health_remain_blocked(self):
        for seen in (None,{s:{"digest":"sha256:"+self.plan[s],"health":"healthy"} for s in ("node","jvm")}):
            self.assertEqual(self.prepare(health=lambda _:seen),"blocked")
            self.assertEqual(self.log[-1]["reason"],"candidate_health_unverified")
            self.assertIsNone(self.log[-1]["verified"])
    def test_unknown_rollback_and_missing_exact_pair_stay_blocked(self):
        self.assertEqual(self.prepare(prepared_images=lambda:False),"blocked")
        self.assertEqual(self.log[-1]["reason"],"candidate_artifacts_unverified")
        self.check.update(state="blocked",blocked=["previous_container_exists"])
        self.assertEqual(self.prepare(),"blocked")
        self.assertEqual(self.log[-1]["reason"],"previous_container_exists")
    def test_changes_during_observation_cannot_issue_positive(self):
        def drift(**kwargs):
            self.pin="0"*64
            return self.check
        with self.assertRaisesRegex(ValueError,"source-window-changed"):
            self.prepare(validate=drift)
        self.assertEqual([x["state"] for x in self.log],["preparing"])
    def test_isolated_envelope_requires_signature_age_scope_and_same_candidate(self):
        doc={**TARGET,"purpose":"odisseu-isolated-candidate-health-v1","sourcePlanHash":self.pin,
            "verified":EXPECTED_HEALTH,"operation":"isolated-health-check","productionChanged":False,"checkedAt":999}
        make=lambda data:{"payload":packed(json.dumps(data).encode()),"signature":packed(b"*"*64)}
        ok=lambda *_:True
        self.assertEqual(isolated_health(make(doc),ok,self.pin,self.t),EXPECTED_HEALTH)
        for bad in ({"sha":self.plan["sha"]},{"checkedAt":self.t-601},{"productionChanged":True},{"sourcePlanHash":"0"*64}):
            self.assertIsNone(isolated_health(make({**doc,**bad}),ok,self.pin,self.t))
        self.assertIsNone(isolated_health(make(doc),lambda *_:False,self.pin,self.t))

if __name__=="__main__":unittest.main()
