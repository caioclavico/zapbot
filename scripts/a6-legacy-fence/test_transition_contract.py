from contextlib import nullcontext
from dataclasses import replace
from unittest import TestCase,main
import hmac
from transition_contract import *

class Ledger:
 def __init__(self):self.rows={}
 def existing(self,k):return k in self.rows
 def reserve_durable(self,k):assert k not in self.rows;self.rows[k]="pending"
 def consult(self,k):return self.rows[k]
 def complete(self,k,result):self.rows[k]=result

class Driver:
 fixture_only=True
 def __init__(self):
  self.obs=Observation(ORIGIN,"1"*64,"2"*64,7,8,9,True,False,"open")
  self.calls=[];self.mode="ok"
 def lock(self):return nullcontext()
 def observe(self):return self.obs
 def suspend_and_drain(self):
  self.calls.append("suspend")
  if self.mode=="drift":self.obs=replace(self.obs,announcer="suspended",control_inode=123)
  else:self.obs=replace(self.obs,announcer="suspended",control_inode=456)
  return 456
 def arm_and_attest(self,obs,tx):
  self.calls.append("fence")
  if self.mode=="crash":raise RuntimeError("simulated-crash")
  return {"transaction":tx,"binding":proof_hash(obs.binding()),"immutable":self.mode!="unproven",
          "same_inode":True,"blocked_routes":ROUTES,"pending":True}
 def invoke_corrected_only(self,tx):self.calls.append("corrected-only");return "complete"

class Cases(TestCase):
 def setUp(self):
  self.b=Driver();self.j=Ledger();self.now=1_000
  self.doc={"action":"first-origin-guarded-transition","transaction":"a"*48,
            "preflight":prepare(self.b.obs),"issuedAt":1000,"expiresAt":1120}
 def run_it(self,good=True):
  sign=hmac.digest(b"only-nonproduction-fixture",DOMAIN+canonical(self.doc),"sha256")
  return execute_for_fixture(self.doc,sign if good else bytes(32),clock=lambda:self.now,backend=self.b,journal=self.j,
          verify=lambda body,sig:hmac.compare_digest(hmac.digest(b"only-nonproduction-fixture",body,"sha256"),sig))
 def test_preflight_read_then_ordered_transition(self):
  self.assertEqual(self.b.calls,[])
  self.assertEqual(self.run_it(),"complete")
  self.assertEqual(self.run_it(),"complete")
  self.assertEqual(self.b.calls,["suspend","fence","corrected-only"])
 def test_unsigned_has_no_actions(self):
  with self.assertRaisesRegex(Refused,"signature"):self.run_it(False)
  self.assertEqual(self.b.calls,[])
 def test_expired_has_no_actions(self):
  self.now=1120
  with self.assertRaisesRegex(Refused,"expired"):self.run_it()
  self.assertEqual(self.b.calls,[])
 def test_unproven_fence_prevents_driver(self):
  self.b.mode="unproven"
  with self.assertRaisesRegex(Refused,"fence-unproven"):self.run_it()
  self.assertEqual(self.b.calls,["suspend","fence"])
  self.assertEqual(self.run_it(),"pending")
 def test_source_change_prevents_suspend(self):
  self.b.obs=replace(self.b.obs,source_container="b"*64)
  with self.assertRaisesRegex(Refused,"signed-preflight-drift"):self.run_it()
  self.assertEqual(self.b.calls,[])
 def test_inode_change_prevents_driver(self):
  self.b.mode="drift"
  with self.assertRaisesRegex(Refused,"suspension-proof-drift"):self.run_it()
  self.assertEqual(self.b.calls,["suspend"])
 def test_crash_does_not_suspend_twice(self):
  self.b.mode="crash"
  with self.assertRaisesRegex(RuntimeError,"simulated-crash"):self.run_it()
  self.assertEqual(self.run_it(),"pending")
  self.assertEqual(self.b.calls,["suspend","fence"])
if __name__=="__main__":main(verbosity=2)
