from copy import deepcopy
import unittest
from a6_node_baseline_lab import (LabEngine, LIVE, SAVED, PREP, HOTFIX,
                                  SCOPE, SCOPE_ENV, LABEL, qualify, rehearse)


def pair():
    mount = {"Destination": "/session", "Source": "/fixture/session",
             "Mode": "rw", "Type": "bind", "RW": True}
    retained = {"Id": "a" * 64, "Name": "/odisseu-node-retained-" + "b" * 48,
                "Image": HOTFIX, "Mounts": [mount],
                "State": {"Running": False, "Status": "exited", "Pid": 0},
                "HostConfig": {"AutoRemove": False, "RestartPolicy": {"Name": "no"},
                               "Binds": ["/fixture/session:/session"]},
                "Config": {"Env": ["EXAMPLE=value"], "Cmd": ["node"],
                           "Labels": {LABEL: "13dc135ad76feba54673ad77c4dd57b08cc653c6"}}}
    prep = deepcopy(retained)
    prep.update(Id="c" * 64, Name=LIVE, Image=PREP,
                State={"Running": True, "Status": "running", "Pid": 123,
                       "Health": {"Status": "healthy"}})
    prep["Config"]["Labels"][LABEL] = "66463cfc49c9325526554bf04024244ceb0bccbf"
    for target in sorted(SCOPE):
        prep["Mounts"].append({"Destination": target, "Source": "/fixture" + target,
                               "Type": "bind", "RW": False})
        prep["HostConfig"]["Binds"].append("/fixture" + target + ":" + target + ":ro")
    prep["Config"]["Env"] += [k + "=fixture" for k in sorted(SCOPE_ENV)]
    return prep, retained


class Tests(unittest.TestCase):
    def test_rehearsal_preserves_both_containers_with_one_running_node(self):
        e = LabEngine(*pair())
        self.assertEqual(rehearse(e), "hotfix-open")
        self.assertEqual(e.at(LIVE)["Image"], HOTFIX)
        self.assertFalse(e.at(SAVED)["State"]["Running"])
        self.assertEqual(len(e.objects), 2)

    def test_recover_after_failure_or_lost_response_in_every_operation(self):
        for op in ("drain", "stop", "rename", "start", "open"):
            for side in ("before", "after"):
                with self.subTest(op=op, side=side):
                    e = LabEngine(*pair(), failure=op + "-" + side)
                    self.assertEqual(rehearse(e), "preparation-recovered")
                    self.assertEqual(e.at(LIVE)["Image"], PREP)
                    self.assertTrue(e.at(LIVE)["State"]["Running"])
                    self.assertEqual(sum(c["State"]["Running"] for c in e.objects.values()), 1)
                    self.assertFalse(e.queued)

    def test_reject_changed_session_binding(self):
        p, r = pair()
        r["Mounts"][0]["Source"] = "/wrong/session"
        e = LabEngine(p, r)
        with self.assertRaisesRegex(ValueError, "persistent-mount-drift"):
            rehearse(e)
        self.assertEqual(e.actions, [])

    def test_reject_changed_runtime_and_image(self):
        p, r = pair()
        r["Config"]["Env"] = ["EXAMPLE=different"]
        with self.assertRaisesRegex(ValueError, "runtime-environment-drift"):
            qualify(p, r)
        p, r = pair()
        r["Image"] = PREP
        with self.assertRaisesRegex(ValueError, "image-role"):
            qualify(p, r)

    def test_reject_if_locked_elsewhere(self):
        e = LabEngine(*pair())
        e.held = False
        with self.assertRaisesRegex(ValueError, "lab-only"):
            rehearse(e)
        self.assertEqual(e.actions, [])


if __name__ == "__main__":
    unittest.main()
