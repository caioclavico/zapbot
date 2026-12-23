from contextlib import contextmanager
import unittest
from types import SimpleNamespace
from protected_test_dispatch_transport import Transport

class Lane(unittest.TestCase):
    def test_same_listener_survives_start_and_delivery(self):
        events=[]
        m={"environment":"test","session":"real-key-in-fixture"}
        class Lease:
            _pin={"inode":1}
            def matches_native_handoff(self): return True
        class Broker:
            @contextmanager
            def prebind(self,reserve):
                events.append("bind"); yield Lease(); events.append("close")
            @contextmanager
            def claim(self,reserve,lease):
                events.append("claim"); yield "endpoint"
        class Delivery:
            def send(self,reserve,witness,lease,endpoint): events.append("send")
            def observe(self,reserve): events.append("observe"); return None
        class Authority:
            def observe_owned_handoff_ready_to_close(self,m,lease):
                events.append("before-close"); return True
            def observe_owned_handoff_exit(self,m,pin):
                events.append("exit"); return True
            def retire_owned_handoff_via_protected_service(self,m,pin): events.append("retire-owned")
            def observe_owned_handoff_path_retired(self,m,pin): return True
        t=Transport(SimpleNamespace(locked=True),Broker(),Delivery())
        start={"step":"start","runtime":m}; deliver={"step":"deliver","runtime":m}
        with self.assertRaisesRegex(ValueError,"same-lease"): t.deliver(deliver,{})
        self.assertTrue(t.before_one_start(start))
        events.append("start")
        with self.assertRaisesRegex(ValueError,"prebind-replayed"): t.before_one_start(start)
        t.deliver(deliver,{})
        self.assertIsNone(t.observe_delivery(deliver))
        t.close_after_protected_exit(Authority())
        self.assertEqual(events,["bind","start","claim","send","observe","before-close","close","exit","retire-owned"])
