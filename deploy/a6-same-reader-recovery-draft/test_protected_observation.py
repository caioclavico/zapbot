import copy
from datetime import datetime
import unittest

from protected_observation import Observations, Pin, TermReservation

BEFORE="2026-12-16T07:00:00Z"
ISSUED="2026-12-16T07:00:02Z"
AFTER="2026-12-16T07:00:04Z"
def ns(v):
    return int(datetime.fromisoformat(v.replace("Z","+00:00")).timestamp())*10**9


class Contract(unittest.TestCase):
    def setUp(self):
        self.pin=Pin("a"*64,"sha256:"+"b"*64,"c"*64,"boot",BEFORE)
        self.marker=(1,2,ns(AFTER))
        self.scope="d"*64
        self.ok=True
        self.obj={"Id":self.pin.cid,"Image":self.pin.image,
                  "HostConfig":{"RestartPolicy":{"Name":"no"}},
                  "State":{"Running":False,"Status":"exited","StartedAt":BEFORE,
                           "FinishedAt":AFTER,"ExitCode":0,"Pid":0}}
        self.o=Observations(pin=self.pin,docker_read=lambda _:copy.deepcopy(self.obj),
                           definition=lambda _:"c"*64,boot_read=lambda:"boot",
                           guard=lambda:self.ok,clock=lambda:ns(AFTER)+10**9,
                           maintenance_read=lambda _:(self.marker,{"phase":"quiescent","quiescentAt":AFTER}),
                           explicit_ready=lambda state:state.get("ready",False))
        self.r=TermReservation(ns(ISSUED),(1,2,ns(BEFORE)))

    def ready(self):
        self.obj["State"].update(Running=True,Status="running",StartedAt=AFTER,Pid=121,ready=True)

    def test_observed_exit_reconciles(self):
        self.assertEqual(self.o.voluntary_exit(self.r)["exitCode"],0)

    def test_stale_marker_is_not_a_voluntary_exit(self):
        self.marker=self.r.prior_marker
        self.assertIsNone(self.o.voluntary_exit(self.r))

    def test_running_and_forced_exit_remain_inconclusive(self):
        self.obj["State"].update(Running=True,Status="running")
        self.assertIsNone(self.o.voluntary_exit(self.r))
        self.obj["State"].update(Running=False,Status="exited",ExitCode=137)
        self.assertIsNone(self.o.voluntary_exit(self.r))

    def test_start_does_not_require_second_dispatch(self):
        self.assertIsNone(self.o.started_incarnation(ns(ISSUED),"boot"))
        self.ready()
        self.assertEqual(self.o.started_incarnation(ns(ISSUED),"boot")["startedAt"],AFTER)

    def test_object_and_fence_drift_refused(self):
        self.obj["Id"]="e"*64
        with self.assertRaisesRegex(ValueError,"definition-divergent"):
            self.o.voluntary_exit(self.r)
        self.ok=False
        with self.assertRaisesRegex(ValueError,"observation-fence"):
            self.o.voluntary_exit(self.r)

    def test_two_authenticated_reads(self):
        self.ready()
        calls=[]
        def read(p):
            calls.append(p)
            return {"scopeCount":10,"scopeSha256":self.scope}
        self.assertEqual(self.o.authenticated_health_twice(
            delivery="one",verify_delivery=lambda d:d=="one",read_scope=read,scope_commitment=self.scope)["count"],10)
        self.assertEqual(calls,[(121,AFTER)]*2)

    def test_scope_drift_and_missing_handoff_refused(self):
        self.ready()
        values=iter([{"scopeCount":10,"scopeSha256":self.scope},{"scopeCount":10,"scopeSha256":"e"*64}])
        with self.assertRaisesRegex(ValueError,"scope-unproved"):
            self.o.authenticated_health_twice(delivery="one",verify_delivery=lambda _:True,
                read_scope=lambda _:next(values),scope_commitment=self.scope)
        with self.assertRaisesRegex(ValueError,"descriptor-unconfirmed"):
            self.o.authenticated_health_twice(delivery="other",verify_delivery=lambda _:False,
                read_scope=lambda _:self.fail("must not read"),scope_commitment=self.scope)

if __name__=="__main__":unittest.main()
