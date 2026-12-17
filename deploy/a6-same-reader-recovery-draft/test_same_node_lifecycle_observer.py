import unittest
import same_node_lifecycle_observer as x


class Lifecycle(unittest.TestCase):
    def test_only_fresh_exit_zero_and_same_object(self):
        r={"attempt":"a","objectId":"o","imageDigest":"i"}
        pre={"attempt":"a","safe":True,"start":"2026-12-16T00:00:00Z",
             "observedSecond":x.stamp("2026-12-16T00:01:00Z"),"beforeMaintenance":"old"}
        node={"Id":"o","Image":"sha256:i","State":{"Status":"exited","Running":False,
              "Pid":0,"ExitCode":0,"OOMKilled":False,"StartedAt":pre["start"],
              "FinishedAt":"2026-12-16T00:01:03Z"}}
        app={"digest":"new","document":{"phase":"quiescent","startedAt":"2026-12-16T00:01:01Z",
             "quiescentAt":"2026-12-16T00:01:02Z"}}
        fact=x.voluntary_exit(r,pre,node,app)
        self.assertIsNotNone(fact)
        for bad in ({"ExitCode":143},{"OOMKilled":True},{"Pid":40}):
            self.assertIsNone(x.voluntary_exit(r,pre,node | {"State":node["State"]|bad},app))
        self.assertIsNone(x.voluntary_exit(r,pre,node,app | {"digest":"old"}))
        self.assertIsNone(x.voluntary_exit(r,pre,node,app | {"document":app["document"] |
                          {"startedAt":"2026-12-16T00:00:15Z"}}))
        new=node | {"State":node["State"] | {"Pid":42,"Running":True,"Status":"running",
                                            "StartedAt":"2026-12-16T00:01:10Z"}}
        self.assertEqual(x.same_object_restart(r,fact,new,app)["pid"],42)
        self.assertIsNone(x.same_object_restart(r,fact,new,app | {"digest":"old"}))
        with self.assertRaises(ValueError):
            x.same_object_restart(r,fact,new | {"Id":"different"},app)
