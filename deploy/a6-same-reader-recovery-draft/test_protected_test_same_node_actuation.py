import unittest
from unittest.mock import patch
import protected_test_same_node_actuation as a

H="a"*64
M={"attempt":H,"objectId":H,"imageDigest":H,"definitionSha256":H,"environment":"test"}
W={"safe":True}
V={"runtime":M,"attempt":H,"step":"drain","preconditionSha256":a.guard.sha(a.guard.enc(W))}
GOOD={"Id":H,"Image":"sha256:"+H,"State":{"Running":True,"Status":"running","Pid":34},
      "HostConfig":{"RestartPolicy":{"Name":"no"}}}

class Fixture:
    def __init__(self):
        self.used=False
        self.complete=True
    def observe_installed_certified_services(self):
        return {"schema":a.CONTRACT,"mode":"test","stages":list(a.ESTEPS),
                "exactEndpointRetirement":self.complete,"nativeDeliveryProducer":True,
                "durableObservedCompletion":True,"sameInstanceActivation":True}
    def held_for_this_process(self):return True
    def read_exact_reservation(self,_step,_reserve):return True
    def consume_dispatch_slot_once(self,_step,_reserve):
        if self.used:return False
        self.used=True
        return True
    def observe_exact_registration(self,_):return M
    def observe_step_precondition(self,_step,_runtime):return W
    def observe_docker_same_object(self,_):return GOOD
    def complete_definition_sha256(self,_):return H

class ClosedActuation(unittest.TestCase):
    def test_only_exact_term_or_start_paths(self):
        self.assertEqual(a.exact_route("drain",H),"/containers/"+H+"/kill?signal=SIGTERM")
        self.assertEqual(a.exact_route("start",H),"/containers/"+H+"/start")
        for verb,target in (("kill",H),("stop",H),("retire-reader",H),
                            ("start","../whatever"),("start",H+"/stop")):
            with self.assertRaises(ValueError):a.exact_route(verb,target)
    def test_partial_service_cannot_reach_engine_or_slot(self):
        f=Fixture()
        f.complete=False
        b=a.Actuation(operations=f,unit_sha=H,booking=f)
        with patch.object(a,"service_observation"),patch.object(a,"emit_engine_request") as engine:
            with self.assertRaisesRegex(ValueError,"retirement-or-delivery-unavailable"):
                b.dispatch_once("drain",V,W)
            engine.assert_not_called()
            self.assertFalse(f.used)
    def test_stale_runtime_state_refuses_restart(self):
        with self.assertRaisesRegex(ValueError,"exit-unproved"):
            a.validate_dispatch_state("start",GOOD)
    def test_ambiguous_engine_can_never_consume_slot_again(self):
        f=Fixture()
        b=a.Actuation(operations=f,unit_sha=H,booking=f)
        with patch.object(a,"service_observation"),patch.object(a.readback,"require_durable_maintenance"),patch.object(a,"emit_engine_request",side_effect=TimeoutError) as engine:
            with self.assertRaises(TimeoutError):b.dispatch_once("drain",V,W)
            with self.assertRaisesRegex(ValueError,"replayed"):b.dispatch_once("drain",V,W)
            engine.assert_called_once_with("drain",H)
