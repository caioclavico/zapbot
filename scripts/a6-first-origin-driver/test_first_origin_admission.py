import hmac,unittest
from contextlib import contextmanager
from first_origin_admission import *

class Journal:
    def __init__(self):self.rows={}
    def get(self,k,v):return self.rows.get((k,v))
    def write(self,k,v,d):
        assert (k,v) not in self.rows;self.rows[k,v]=d
    def unresolved(self):return any(e=="attempt" and (k,"outcome") not in self.rows for k,e in self.rows)
class Box:
    def __init__(self,pins):
        self.is_held=False;self.marker=False;self.events=[]
        self.proved=True;self.artifacts=True;self.engine_result="completed"
        self.receipt=dict(kind="first-origin-preflight-v1",announcer="open",hold=True,origin=ORIGIN,profile=pins)
    @contextmanager
    def lock(self):
        assert not self.is_held
        self.is_held=True
        try:yield lambda:self.is_held
        finally:self.is_held=False
    def pending(self):return self.marker
    def preflight_locked(self):assert self.is_held;return self.receipt
    def verify_archives(self,pins):assert self.is_held;return self.artifacts
    def mark_pending(self,t,r):
        assert self.is_held and not self.marker
        self.marker=True;self.events.append("mark")
    def suspend_and_fence(self,receipt,t,r):
        assert self.is_held and self.marker
        self.events.append("suspend+fence")
        return dict(transaction=t,marker=r,hold=True,announcer="suspended",inflight=False,same_inode=self.proved,guardedLegacyRoutes=True)
    def first_origin_driver(self,receipt,pins,t,r):
        assert self.is_held and self.marker
        return self
    def run_once(self):self.events.append("driver");return self.engine_result
class Tests(unittest.TestCase):
    def setUp(self):
        self.pins={r:"sha256:"+str(i+1)*64 for i,r in enumerate(sorted(ROLES))}
        self.box=Box(self.pins);self.j=Journal()
        self.doc=dict(action=ACTION,releaseSha=RELEASE,transaction="a"*48,profileSha256=digest(self.pins),
                      identities=dict(self.pins),runtimeReceiptSha256=digest(self.box.receipt),issuedAt=10,expiresAt=130)
    def run_it(self,bad=False):
        raw=canonical(self.doc);mac=lambda d:hmac.digest(b"tests only",d,"sha512")
        return execute(raw,bytes(64) if bad else mac(DOMAIN+raw),pins=self.pins,clock=lambda:11,
                       verify=lambda d,s:hmac.compare_digest(mac(d),s),backend=self.box,journal=self.j)
    def test_auth_precedes_fence_and_driver(self):
        self.assertEqual(self.run_it()["state"],"completed")
        self.assertEqual(self.box.events,["mark","suspend+fence","driver"])
        with self.assertRaisesRegex(ValueError,"existing"):self.run_it()
    def test_no_fence_on_bad_auth(self):
        with self.assertRaisesRegex(ValueError,"signature"):self.run_it(True)
        self.assertEqual(self.box.events,[])
    def test_no_fence_on_wrong_role(self):
        self.doc["identities"]["scope-reader"],self.doc["identities"]["candidate"]=self.doc["identities"]["candidate"],self.doc["identities"]["scope-reader"]
        with self.assertRaisesRegex(ValueError,"role"):self.run_it()
        self.assertEqual(self.box.events,[])
    def test_no_suspension_on_unverified_artifacts(self):
        self.box.artifacts=False
        with self.assertRaisesRegex(ValueError,"artifact"):self.run_it()
        self.assertEqual(self.box.events,[])
    def test_incomplete_fence_never_calls_driver(self):
        self.box.proved=False
        with self.assertRaisesRegex(ValueError,"fence"):self.run_it()
        self.assertEqual(self.box.events,["mark","suspend+fence"])
        self.assertTrue(self.j.unresolved())
    def test_unknown_outcome_preserves_attempt(self):
        self.box.engine_result="unknown"
        with self.assertRaisesRegex(ValueError,"recovery-pending"):self.run_it()
        self.assertTrue(self.j.unresolved())
if __name__=="__main__":unittest.main(verbosity=2)
