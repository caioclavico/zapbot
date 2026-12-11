import importlib.util
from pathlib import Path
import unittest
from a6_node_baseline_lab import HOTFIX, LIVE, PREP, LabEngine
from a6_node_baseline_transition import restore_baseline

spec = importlib.util.spec_from_file_location("fixture", Path(__file__).with_name("test-a6-node-baseline-lab.py"))
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)


class Adapter:
    def __init__(self, failure=None):
        self.a, self.b = fixture.pair()
        self.engine = LabEngine(self.a, self.b)
        self.failure = failure
        self.mutated = []
        self.journal = []

    def guard(self):
        if not self.engine.held:
            raise ValueError("lock-lost")

    def preflight(self):
        return True

    def record(self, row):
        self.journal.append(row)

    def observe(self):
        return self.inspect(self.a["Id"]), self.inspect(self.b["Id"])

    def exists(self, n):
        return self.engine.at(n) is not None

    def inspect(self, ident):
        from copy import deepcopy
        return deepcopy(self.engine.objects[ident])

    def act(self, op, ident, arg=None):
        self.mutated.append(op)
        self.engine.act(op, ident, arg)
        if self.failure == op:
            self.failure = None
            raise ValueError("lost-response")

    def drain(self, i):
        self.act("drain", i)

    def stop(self, i):
        self.act("stop", i)

    def rename(self, i, n):
        self.act("rename", i, n)

    def start_unique(self, i, *, peer):
        assert not self.inspect(peer)["State"]["Running"]
        self.act("start", i)

    def open(self, i):
        self.act("open", i)

    def restore_phase(self, i):
        self.open(i)

    def wait_ready(self, i):
        assert self.inspect(i)["State"]["Running"]
        if self.failure == "health":
            self.failure = None
            raise ValueError("timeout")

    def protect_jvm(self):
        pass

    def run(self):
        return restore_baseline(self, guard=self.guard, preflight=self.preflight, record=self.record)


class Tests(unittest.TestCase):
    def test_pass_reopens_exact_hotfix_and_keeps_both(self):
        a = Adapter()
        self.assertEqual(a.run(), "hotfix-open")
        self.assertEqual(a.engine.at(LIVE)["Image"], HOTFIX)
        self.assertEqual(a.journal[-1]["status"], "open")
        self.assertEqual(len(a.engine.objects), 2)

    def test_lost_reply_or_unhealthy_hotfix_recovers_before_return(self):
        for fault in ("drain", "stop", "rename", "start", "health", "open"):
            with self.subTest(fault=fault):
                a = Adapter(fault)
                self.assertEqual(a.run(), "preparation-restored")
                self.assertEqual(a.engine.at(LIVE)["Image"], PREP)
                self.assertEqual(a.journal[-1]["status"], "restored")
                self.assertEqual(sum(x["State"]["Running"] for x in a.engine.objects.values()), 1)

    def test_preflight_blocks_before_touching_node(self):
        a = Adapter()
        def refused():
            raise ValueError("wrong-plan")
        a.preflight = refused
        with self.assertRaisesRegex(ValueError, "wrong-plan"):
            a.run()
        self.assertEqual(a.mutated, [])
        self.assertEqual(a.journal, [])


if __name__ == "__main__":
    unittest.main()
