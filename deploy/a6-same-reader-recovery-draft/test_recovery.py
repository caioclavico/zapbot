import os
from pathlib import Path
import tempfile
import unittest
from journal import Journal as DiskJournal
from recovery import NAMES, Plan, Recovery, Refusal


class Crash(Exception):
    pass


class Journal:
    def __init__(self):
        self.records = {}

    def get(self, key):
        return self.records.get(key)

    def put(self, key, data):
        if self.records.setdefault(key, data) != data:
            raise Refusal("test-journal-conflict")


class Fixture:
    def __init__(self):
        self.plan = Plan("0"*64, "1"*64, "2"*64, "3"*64, "4"*64,
                         "boot", "before", ((1, 10, 1, 1), (1, 11, 1, 1)))
        self.runtime = dict(id=self.plan.object_id, definition=self.plan.definition,
                            image=self.plan.image, boot="boot", started="before", running=True)
        self.endpoints = dict(zip(NAMES, self.plan.endpoints))
        self.term, self.removals, self.starts, self.sends = [], [], [], []
        self.sessions, self.witness = {}, {}
        self.marker = None
        self.dependent = False
        self.confirmed = None

    def protected(self, p):
        return self.marker in (None, p.transaction)

    def node(self):
        return self.runtime.copy()

    def arm_marker(self, p):
        self.marker = p.transaction

    def complete_marker(self, p):
        assert self.marker in (None, p.transaction)
        self.marker = None

    def request_voluntary_drain(self, started):
        assert self.runtime["running"] and self.runtime["started"] == started
        self.term.append(started)
        self.runtime["running"] = False
        self.witness[started] = ["graceful", started, 0]

    def await_voluntary_exit(self, started):
        return self.voluntary_exit(started)

    def voluntary_exit(self, started):
        return self.witness.get(started)

    def retirement_permitted(self):
        return self.dependents_absent()

    def dependents_absent(self):
        return not self.runtime["running"] and not self.dependent

    def endpoint(self, name):
        return self.endpoints.get(name)

    def retire_exact_endpoint(self, name, pin):
        assert self.retirement_permitted() and self.endpoints[name] == pin
        self.removals.append((name, pin))
        del self.endpoints[name]

    def dispatch_new_session(self, round_no):
        self.sessions[round_no] = "session-" + str(round_no)

    def observe_session(self, round_no):
        return self.sessions.get(round_no)

    def start_same_object(self, session):
        self.starts.append((self.runtime["id"], session))
        self.runtime.update(running=True, started="started-" + session)

    def verify_start(self, session, row):
        return row["started"] == "started-" + session

    def observe_delivery(self, session):
        return self.confirmed

    def deliver_once(self, session):
        assert session not in self.sends
        self.sends.append(session)
        self.confirmed = [session, self.runtime["started"]]
        return self.confirmed

    def verify_delivery(self, session, handoff):
        return handoff == [session, self.runtime["started"]] and self.runtime["running"]

    def close_exact_session(self, session):
        assert not self.node()["running"]
        self.confirmed = None
        return True

    def authenticated_health_twice(self, session):
        v = {"ready": True, "chromium": True, "count": 10, "scope": self.plan.scope}
        return v, v.copy()


class Contract(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        self.j = Journal()

    def invoke(self, stop=None):
        def hook(key):
            if key == stop:
                raise Crash(key)
        return Recovery(self.f.plan, self.j, self.f, hook).run()

    def test_disk_journal_resumes_after_interruption(self):
        with tempfile.TemporaryDirectory() as folder:
            self.j = DiskJournal(Path(folder).resolve(), uid=os.getuid())
            with self.assertRaises(Crash):
                self.invoke("round.0.delivery-reserved")
            self.j = DiskJournal(Path(folder).resolve(), uid=os.getuid())
            self.assertEqual(self.invoke(), "complete")
            with self.assertRaisesRegex(ValueError, "conflicting-record"):
                self.j.put("original.term", "wrong")
            self.assertEqual(self.f.sends, ["session-1"])

    def test_same_object_end_to_end_in_model(self):
        self.assertEqual(self.invoke(), "complete")
        self.assertEqual(self.f.starts, [(self.f.plan.object_id, "session-0")])
        self.assertEqual(self.f.term, ["before"])
        self.assertEqual(len(self.f.removals), 2)
        self.assertEqual(self.f.sends, ["session-0"])
        self.assertIsNone(self.f.marker)
        self.assertEqual(self.invoke(), "complete")
        self.assertEqual(self.f.sends, ["session-0"])

    def test_after_drain(self):
        with self.assertRaises(Crash):
            self.invoke("original.exit")
        self.assertEqual(self.invoke(), "complete")
        self.assertEqual(self.f.term, ["before"])
        self.assertEqual(len(self.f.removals), 2)

    def test_absent_reserved_inode_is_not_unlinked_again(self):
        with self.assertRaises(Crash):
            self.invoke("residue." + NAMES[0])
        self.f.retire_exact_endpoint(NAMES[0], self.f.plan.endpoints[0])
        self.assertEqual(self.invoke(), "complete")
        self.assertEqual(len(self.f.removals), 2)

    def test_reserved_without_confirmation_rotates(self):
        with self.assertRaises(Crash):
            self.invoke("round.0.delivery-reserved")
        self.assertEqual(self.invoke(), "complete")
        self.assertEqual(self.f.sends, ["session-1"])
        self.assertEqual(self.f.term, ["before", "started-session-0"])
        self.assertEqual(len(self.f.removals), 2)

    def test_rotation_closure_interrupted(self):
        with self.assertRaises(Crash):
            self.invoke("round.0.delivery-reserved")
        with self.assertRaises(Crash):
            self.invoke("round.0.close-reserved")
        self.assertEqual(self.invoke(), "complete")
        self.assertEqual(self.f.sends, ["session-1"])
        self.assertEqual(len(self.f.removals), 2)

    def test_existing_delivery_is_observed_and_not_resent(self):
        with self.assertRaises(Crash):
            self.invoke("round.0.delivery-reserved")
        self.f.deliver_once("session-0")
        self.assertEqual(self.invoke(), "complete")
        self.assertEqual(self.f.sends, ["session-0"])

    def test_foreign_descriptor_refused(self):
        with self.assertRaises(Crash):
            self.invoke("round.0.delivery-reserved")
        self.f.confirmed = ("foreign-session", self.f.runtime["started"])
        with self.assertRaisesRegex(Refusal, "delivery-session-divergent"):
            self.invoke()
        self.assertEqual(self.f.sends, [])

    def test_running_dependent_refused(self):
        self.f.dependent = True
        with self.assertRaisesRegex(Refusal, "live-dependent-or-descriptor"):
            self.invoke()
        self.assertEqual(self.f.removals, [])

    def test_object_definition_drift_refused(self):
        self.f.runtime["definition"] = "e"*64
        with self.assertRaisesRegex(Refusal, "object-divergent"):
            self.invoke()
        self.assertEqual(self.f.term, [])

    def test_endpoint_inode_drift_refused(self):
        self.f.endpoints[NAMES[0]] = (1, 33, 1, 1)
        with self.assertRaisesRegex(Refusal, "endpoint-replaced"):
            self.invoke()
        self.assertEqual(self.f.removals, [])

    def test_unproved_voluntary_exit_refused_no_escalation(self):
        self.f.request_voluntary_drain = self.f.term.append
        with self.assertRaisesRegex(Refusal, "voluntary-exit-unproved"):
            self.invoke()
        with self.assertRaisesRegex(Refusal, "voluntary-exit-unproved"):
            self.invoke()
        self.assertEqual(self.f.term, ["before"])

    def test_scope_divergence_keeps_marker(self):
        self.f.authenticated_health_twice = lambda session: ({}, {"count": 10})
        with self.assertRaisesRegex(Refusal, "health-or-scope-unproved"):
            self.invoke()
        self.assertIsNotNone(self.f.marker)


if __name__ == "__main__":
    unittest.main()
