from contextlib import contextmanager
import unittest
from unittest.mock import patch

import protected_test_first_open as first

H="a"*64
M={k:H for k in first.FIELDS-{"kind","environment","boot","issuedAt","expiresAt"}}
M|={"kind":first.KIND,"environment":"test","boot":"11111111-1111-1111-1111-111111111111",
    "issuedAt":10,"expiresAt":120}

class Book:
    def __init__(self): self.rows={}
    @contextmanager
    def lock(self): yield
    def get(self,k): return self.rows.get(k)
    def put(self,k,v):
        assert k not in self.rows
        self.rows[k]=v

class Observer:
    def __init__(self,ready=True): self.ready=ready; self.events=[]
    def observe_first_open_binding(self,key): return first.identity(M)
    def observe_no_legacy_lane(self): return True
    def verify_lab_enrollment_authority(self,raw,sig):
        return raw.startswith(first.DOMAIN) and len(sig)==64
    def observe_first_open_capabilities(self,b):
        return {"firstOpenLane":True,"brokerPreparedBeforeStart":True,"nativeInitialHandoff":True,
                "protectedBrokerExit":True,"protectedLocalCommand":True}
    def observe_exact_test_node(self,b): return {}
    def observe_empty_unpaired_test_profile(self,b): return True
    @contextmanager
    def prebind_initial_transport(self,booking):
        self.events.append("prebind")
        yield self
    def observe_durable_initial_listener(self,booking,lease):
        self.events.append("listen")
        return self.ready
    def initial_one_shot_handoff(self,booking,lease): self.events.append("handoff")
    def observe_native_first_open(self,booking):
        return {"binding":booking["runtime"],"bootstrappedNodePid":23,
                "bootstrappedStartedAt":"2026-12-16T20:00:00Z","nativeFdAccepted":True,
                "phase":"awaiting-test-pairing"}

class FirstOpen(unittest.TestCase):
    def test_unconfirmed_listener_sends_no_start(self):
        o=Observer(ready=False); c=first.FirstOpen(Book(),o,H,clock=lambda:11)
        with patch.object(first.engine,"service_observation"),patch.object(first,"never_started"), \
             patch.object(first.engine,"emit_engine_request") as invoke:
            with self.assertRaisesRegex(ValueError,"listener-not-confirmed"):
                c.open(first.a.enc(M),b"a"*64)
            invoke.assert_not_called()

    def test_order_unchanged_listener_one_start_and_no_nonce_replay(self):
        o=Observer(); c=first.FirstOpen(Book(),o,H,clock=lambda:11)
        with patch.object(first.engine,"service_observation"),patch.object(first,"never_started"), \
             patch.object(first.engine,"emit_engine_request",side_effect=lambda *_:o.events.append("start")) as invoke:
            self.assertEqual(c.open(first.a.enc(M),b"a"*64),"test-first-open-awaits-pairing")
            self.assertEqual(o.events,["prebind","listen","start","listen","handoff"])
            with self.assertRaisesRegex(ValueError,"already-reserved-or-opened"):
                c.open(first.a.enc(M|{"nonce":"b"*64}),b"a"*64)
            invoke.assert_called_once_with("start",H)

    def test_unknown_start_remains_observe_only(self):
        o=Observer(); b=Book(); c=first.FirstOpen(b,o,H,clock=lambda:11)
        with patch.object(first.engine,"service_observation"),patch.object(first,"never_started"), \
             patch.object(first.engine,"emit_engine_request",side_effect=TimeoutError) as invoke:
            with self.assertRaises(TimeoutError):
                c.open(first.a.enc(M),b"a"*64)
            self.assertIsNotNone(b.get("first."+H+".start-reserved"))
            with self.assertRaisesRegex(ValueError,"already-reserved-or-opened"):
                c.open(first.a.enc(M),b"a"*64)
            invoke.assert_called_once_with("start",H)
