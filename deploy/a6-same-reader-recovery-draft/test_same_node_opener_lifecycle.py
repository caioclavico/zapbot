import copy
import unittest
from types import SimpleNamespace

from recovery import Refusal
from same_node_opener_lifecycle import Lifecycle, UNIT, Unit
from render_same_node_opener_hook import render

def h(c):return c*64

class Journal:
    def __init__(self):self.records={}
    def get(self,name):return self.records.get(name)
    def put(self,name,value):
        if name in self.records and self.records[name]!=value:raise ValueError("conflicting-record")
        self.records[name]=copy.deepcopy(value)

class Test(unittest.TestCase):
    def setUp(self):
        self.e=SimpleNamespace(attempt=h("1"),mode="isolated-lab",container=h("2"),
                definition=(("object",h("a")),),scope_count=14,scope_hash=h("3"),
                journal_pin=h("4"),generation=h("5"),boot="abcdefab-1234-1234-1234-abcd1234abcd")
        self.j=Journal()
        self.scene={"legacyMarkerPresent":False,"legacyOpenerInactive":True,
                    "node":{"State":{"Running":False}},"noDependent":True,"noOpenDescriptor":True,
                    "originalEndpointsRetired":True,"voluntaryExit":True}
        self.current=Unit(UNIT,"",self.e.boot,0,"inactive")
        self.fact=None
        a=SimpleNamespace(e=self.e,pin=h("6"),active=self.active)
        self.l=Lifecycle(admission=a,journal=self.j,official_unit=lambda:self.current,
                         observe_termination=lambda *p:self.fact)
        self.s=h("e")
        self.inv="d"*32
        self.scene["openerStartMarker"]=self.l.bind(0,self.s)

    def active(self):
        if self.j.get("outcome") is not None:raise Refusal("same-node-attempt-not-active")
        return copy.deepcopy(self.scene)

    def start(self):
        self.l.reserve_start(0,self.s)
        self.current=Unit(UNIT,self.inv,self.e.boot,0,"activating")
        self.l.birth(0,self.s,invocation=self.inv)
        self.current=Unit(UNIT,self.inv,self.e.boot,123,"active")

    def test_bind_and_exit_exact_invocation(self):
        self.start()
        self.assertEqual(self.l.observe_alive(0,self.s)["pid"],123)
        self.l.reserve_stop(0,self.s)
        with self.assertRaisesRegex(Refusal,"reserved"):
            self.l.reserve_stop(0,self.s)
        self.current=Unit(UNIT,self.inv,self.e.boot,0,"inactive")
        self.fact={"unit":UNIT,"invocation":self.inv,"boot":self.e.boot,"pid":123,
                   "processAbsent":True,"result":"systemd-accepted-term"}
        with self.assertRaisesRegex(Refusal,"exit-unbound"):
            self.l.stop_receipt(0,self.s,invocation="f"*32)
        self.assertTrue(self.l.stop_receipt(0,self.s,invocation=self.inv)["graceful"])

    def test_refuses_other_marker_and_legacy_mix(self):
        self.scene["legacyMarkerPresent"]=True
        with self.assertRaisesRegex(Refusal,"legacy-lane-overlap"):
            self.l.reserve_start(0,self.s)
        self.scene["legacyMarkerPresent"]=False
        self.scene["openerStartMarker"]["attempt"]=h("f")
        with self.assertRaisesRegex(Refusal,"start-fence"):
            self.l.reserve_start(0,self.s)

    def test_durable_start_reservation_never_replays(self):
        self.l.reserve_start(0,self.s)
        self.assertIsNone(self.l.observe_alive(0,self.s))
        with self.assertRaisesRegex(Refusal,"observe-only"):
            self.l.reserve_start(0,self.s)

    def test_wrong_scope_and_replay_after_birth(self):
        self.l.reserve_start(0,self.s)
        self.current=Unit(UNIT,self.inv,self.e.boot,0,"activating")
        marker=self.scene["openerStartMarker"]
        marker["scopeCount"]=10
        with self.assertRaisesRegex(Refusal,"birth-unbound"):
            self.l.birth(0,self.s,invocation=self.inv)
        marker["scopeCount"]=14
        self.l.birth(0,self.s,invocation=self.inv)
        with self.assertRaisesRegex(Refusal,"birth-replayed"):
            self.l.birth(0,self.s,invocation=self.inv)
        self.j.put("outcome",{"complete":True})
        with self.assertRaisesRegex(Refusal,"attempt-not-active"):
            self.l.birth(0,self.s,invocation=self.inv)

    def test_unproved_systemd_exit_refuses_rotation(self):
        self.start();self.l.reserve_stop(0,self.s)
        with self.assertRaisesRegex(Refusal,"exit-not-proven"):
            self.l.stop_receipt(0,self.s,invocation=self.inv)
        with self.assertRaisesRegex(ValueError,"review-required"):
            render(manifest={},files={},unit_text=b"",signed=b"x"*64,verify=lambda *_:True)
