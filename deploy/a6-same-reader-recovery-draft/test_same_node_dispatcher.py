from contextlib import contextmanager
import unittest
import same_node_dispatcher as d

H="a"*64
NOW=100
BASE={k:H for k in d.FIELDS-{"scopeCount","boot","issuedAt","expiresAt","kind","environment"}}
BASE|={"kind":d.KIND,"environment":"test","scopeCount":14,
       "boot":"11111111-2222-3333-4444-555555555555","issuedAt":NOW,"expiresAt":NOW+120}

class Memory:
    def __init__(self):
        self.rows={}
    @contextmanager
    def lock(self): yield
    def get(self,k): return self.rows.get(k)
    def put(self,k,v):
        assert k not in self.rows
        self.rows[k]=v

class Host:
    def __init__(self,m=BASE):
        self.registration=m
        self.calls=[]
        self.results={}
        self.failed=False
        self.drift=False
    def observe_exact_registration(self,attempt):
        obj=d.identity(self.registration)
        return obj|{"session":"b"*64} if self.drift else obj
    def observe_test_actuation_enabled(self): return True
    def verify_lab_enrollment_authority(self,raw,signature):
        return raw==d.DOMAIN+d.guard.enc(self.registration) and signature==b"k"*64
    def observe_step_precondition(self,step,lane):
        return {"safe":True,"attempt":self.registration["attempt"]}
    def dispatch_once(self,step,reserve,witness):
        self.calls.append(step)
        if self.failed: raise OSError("test-only dispatch unknown")
    def observe_step_result(self,step,reserve): return self.results.get(step)
    def confirm(self,step):
        self.results[step]={"attempt":self.registration["attempt"],"step":step,
                             "session":self.registration["session"],"evidenceSha256":"a"*64}
    def observe_authoritative_clean_recovery(self,lane,receipts):
        return receipts.keys()==set(d.ESTEPS)

class Dispatch(unittest.TestCase):
    def context(self):
        self.book=Memory()
        self.host=Host()
        self.d=d.Dispatcher(self.book,self.host,clock=lambda:NOW)
        self.assertEqual(self.d.register(d.guard.enc(BASE),b"k"*64),"test-dispatch-registered")
    def test_replayed_registration_other_environment_and_foreign_attempt_refused(self):
        self.context()
        with self.assertRaisesRegex(ValueError,"replayed"):
            self.d.register(d.guard.enc(BASE),b"k"*64)
        with self.assertRaisesRegex(ValueError,"registration-shape"):
            self.d.register(d.guard.enc(BASE|{"environment":"production"}),b"k"*64)
        with self.assertRaisesRegex(ValueError,"not-registered"):
            self.d.run("b"*64,"drain")
        self.assertEqual(self.host.calls,[])
    def test_uncertain_dispatch_is_never_retried(self):
        self.context()
        self.host.failed=True
        with self.assertRaisesRegex(d.Pending,"uncertain-no-retry"): self.d.run(H,"drain")
        self.host.failed=False
        with self.assertRaisesRegex(d.Pending,"uncertain-no-retry"): self.d.run(H,"drain")
        self.assertEqual(self.host.calls,["drain"])
        self.host.confirm("drain")
        self.assertEqual(self.d.run(H,"drain"),"test-dispatch-confirmed")
        self.assertEqual(self.host.calls,["drain"])
    def test_sequence_session_drift_and_completed_attempt(self):
        self.context()
        with self.assertRaisesRegex(ValueError,"prerequisite"):self.d.run(H,"start")
        self.host.drift=True
        with self.assertRaisesRegex(ValueError,"live-registration-divergent"):self.d.run(H,"drain")
        self.host.drift=False
        for step in d.ESTEPS:
            self.host.confirm(step)
            self.assertEqual(self.d.run(H,step),"test-dispatch-confirmed")
        self.assertEqual(self.d.conclude(H),"test-dispatch-concluded")
        with self.assertRaisesRegex(ValueError,"concluded"):self.d.run(H,"deliver")
        self.assertEqual(self.host.calls,list(d.ESTEPS))
    def test_reserved_after_crash_is_observe_only_even_without_result(self):
        self.context()
        self.book.rows[f"attempt.{H}.step.drain.reserved"]={"attempt":H,"step":"drain",
            "runtime":d.identity(BASE),"preconditionSha256":H}
        with self.assertRaises(d.Pending):self.d.run(H,"drain")
        self.assertEqual(self.host.calls,[])
    def test_original_nonce_lost_does_not_authorize(self):
        self.context()
        del self.book.rows["nonce."+H]
        with self.assertRaisesRegex(ValueError,"registered-attempt-divergent"):self.d.run(H,"drain")
        self.assertEqual(self.host.calls,[])

    def test_interrupted_registration_cannot_dispatch(self):
        self.context()
        del self.book.rows["attempt."+H+".registered"]
        with self.assertRaisesRegex(ValueError,"not-registered"): self.d.run(H,"drain")
        self.assertEqual(self.host.calls,[])
