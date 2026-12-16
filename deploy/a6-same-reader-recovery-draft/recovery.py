"""Resumable, same-object scope-reader recovery protocol.

The production adapter must provide independently observed evidence. This
module neither grants authority nor opens a Docker or systemd connection.
"""
from dataclasses import dataclass
import re

HEX = re.compile(r"[0-9a-f]{64}\Z")
NAMES = ("announcement-scope.sock", "opener-claim.sock")


class Refusal(RuntimeError):
    pass


def require(ok, code):
    if not ok:
        raise Refusal(code)


@dataclass(frozen=True)
class Plan:
    transaction: str
    object_id: str
    definition: str
    image: str
    scope: str
    boot: str
    original_start: str
    endpoints: tuple

    def validate(self):
        require(all(isinstance(v, str) and HEX.fullmatch(v) for v in
                    (self.transaction, self.object_id, self.definition, self.image, self.scope)),
                "same-runtime-invalid-plan")
        require(isinstance(self.boot, str) and self.boot and
                isinstance(self.original_start, str) and self.original_start,
                "same-runtime-invalid-incarnation")
        require(isinstance(self.endpoints, tuple) and len(self.endpoints) == 2 and
                all(isinstance(e, tuple) and len(e) == 4 and
                    all(type(v) is int and v > 0 for v in e) for e in self.endpoints)
                and self.endpoints[0] != self.endpoints[1], "same-runtime-invalid-endpoints")


class Recovery:
    """One invocation advances durable steps; uncertainty never authorizes replay.

    Journal.put is an immutable create-with-compare operation, done under the
    official lock. Backend operations named request/dispatch are called no more
    than once for a durable reservation unless an independent adapter proves
    dispatch never happened. This core never infers that from absence.
    """

    def __init__(self, plan, journal, backend, checkpoint=lambda _: None):
        plan.validate()
        self.plan, self.j, self.b, self.checkpoint = plan, journal, backend, checkpoint

    def fence(self):
        require(self.b.protected(self.plan) is True, "same-runtime-protection-drift")
        n = self.b.node()
        require((n["id"], n["definition"], n["image"], n["boot"]) ==
                (self.plan.object_id, self.plan.definition, self.plan.image, self.plan.boot),
                "same-runtime-object-divergent")
        return n

    def save(self, key, value):
        self.fence()
        self.j.put(key, value)
        require(self.j.get(key) == value, "same-runtime-journal-drift")
        self.checkpoint(key)

    def drain(self, prefix, started):
        n = self.fence()
        key = prefix + ".term"
        done = prefix + ".exit"
        if self.j.get(done) is not None:
            require(self.b.voluntary_exit(started) == self.j.get(done),
                    "same-runtime-exit-record-divergent")
            return
        require(n["started"] == started, "same-runtime-drain-incarnation-drift")
        reservation = self.j.get(key)
        if reservation is None:
            require(n["running"] is True, "same-runtime-unowned-exit")
            self.save(key, started)
            require(self.fence() == n, "same-runtime-drain-pre-dispatch-drift")
            self.b.request_voluntary_drain(started)
        else:
            require(reservation == started, "same-runtime-term-reservation-divergent")
        # Waiting is read-only; the adapter never sends/escalates signals.
        witness = self.b.await_voluntary_exit(started)
        require(witness is not None and witness == self.b.voluntary_exit(started)
                and self.fence()["running"] is False, "same-runtime-voluntary-exit-unproved")
        self.save(done, witness)

    def retire_original(self):
        if self.j.get("residue.complete") is True:
            return
        require(self.b.retirement_permitted() is True and self.fence()["running"] is False,
                "same-runtime-live-dependent-or-descriptor")
        for name, pin in zip(NAMES, self.plan.endpoints):
            key = "residue." + name
            observed = self.b.endpoint(name)
            reservation = self.j.get(key)
            require(reservation in (None, list(pin)), "same-runtime-unexpected-residue-intent")
            if observed is None:
                require(reservation == list(pin), "same-runtime-endpoint-missing-without-intent")
                continue
            require(observed == pin, "same-runtime-endpoint-replaced")
            if reservation is None:
                self.save(key, list(pin))
            # Rechecking the existing exact inode makes this effect idempotent;
            # an already absent inode is never unlinked a second time.
            require(self.b.retirement_permitted() is True and self.fence()["running"] is False,
                    "same-runtime-retirement-fence-drift")
            self.b.retire_exact_endpoint(name, pin)
            require(self.b.endpoint(name) is None, "same-runtime-retirement-unconfirmed")
        self.save("residue.complete", True)

    def checked_session(self, round_no):
        p = "round." + str(round_no)
        session = self.j.get(p + ".session")
        if session is None:
            if self.j.get(p + ".session-reserved") is None:
                require(self.fence()["running"] is False and self.b.retirement_permitted() is True,
                        "same-runtime-session-creation-fence")
                self.save(p + ".session-reserved", round_no)
                self.b.dispatch_new_session(round_no)
            session = self.b.observe_session(round_no)
            require(session is not None, "same-runtime-session-creation-unconfirmed")
            previous = self.j.get("round." + str(round_no - 1) + ".session")
            require(round_no == 0 or (previous is not None and session != previous),
                    "same-runtime-reused-session")
            self.save(p + ".session", session)
        require(self.b.observe_session(round_no) == session, "same-runtime-session-divergent")
        return p, session

    def finish(self, prefix, session, handoff):
        require(self.b.verify_delivery(session, handoff) is True,
                "same-runtime-delivery-not-live")
        a, b = self.b.authenticated_health_twice(session)
        expected = {"ready": True, "chromium": True, "count": 10, "scope": self.plan.scope}
        require(a == b == expected and self.b.verify_delivery(session, handoff) is True,
                "same-runtime-health-or-scope-unproved")
        self.save("outcome", {"session": session, "scopeCount": 10})
        self.b.complete_marker(self.plan)
        return "complete"

    def run(self):
        self.fence()
        if (final := self.j.get("outcome")) is not None:
            self.b.complete_marker(self.plan)  # only exact marker; never re-arm
            return "complete"
        self.b.arm_marker(self.plan)  # compare existing intent + marker, under lock
        self.drain("original", self.plan.original_start)
        self.retire_original()
        round_no = 0
        while round_no < 4:
            prefix = "round." + str(round_no)
            if self.j.get(prefix + ".closed") is not None:
                round_no += 1
                continue
            closed_pending = self.j.get(prefix + ".close-reserved")
            if closed_pending is not None:
                require(closed_pending == self.j.get(prefix + ".session") and
                        self.j.get(prefix + ".rotation.exit") is not None and
                        self.fence()["running"] is False and self.b.dependents_absent() is True,
                        "same-runtime-session-closure-fence")
                require(self.b.close_exact_session(closed_pending) is True and self.b.retirement_permitted() is True,
                        "same-runtime-old-session-closure-unproved")
                self.save(prefix + ".closed", closed_pending)
                round_no += 1
                continue
            p, session = self.checked_session(round_no)
            if (handoff := self.j.get(p + ".delivered")) is not None:
                return self.finish(p, session, handoff)
            if self.j.get(p + ".delivery-reserved") is not None:
                # Observe without re-sending. If binding is not confirmed,
                # retire that incarnation by voluntary exit before a fresh one.
                confirmed = self.b.observe_delivery(session)
                if confirmed is not None:
                    require(self.b.verify_delivery(session, confirmed) is True,
                            "same-runtime-delivery-session-divergent")
                    self.save(p + ".delivered", confirmed)
                    return self.finish(p, session, confirmed)
                n = self.fence()
                started = self.j.get(p + ".started")
                require(started is not None and n["started"] == started,
                        "same-runtime-ambiguous-object-incarnation")
                self.drain(p + ".rotation", started)
                require(self.b.dependents_absent() is True,
                        "same-runtime-session-still-in-use")
                # Adapter closure is exact, independently observed and idempotent.
                self.save(p + ".close-reserved", session)
                require(self.b.close_exact_session(session) is True and self.b.retirement_permitted() is True,
                        "same-runtime-old-session-closure-unproved")
                self.save(p + ".closed", session)
                round_no += 1
                continue
            if self.j.get(p + ".start-reserved") is None:
                require(self.fence()["running"] is False, "same-runtime-unowned-start")
                self.save(p + ".start-reserved", session)
                self.b.start_same_object(session)
            n = self.fence()
            require(n["running"] is True and self.b.verify_start(session, n) is True,
                    "same-runtime-start-unconfirmed")
            self.save(p + ".started", n["started"])
            self.save(p + ".delivery-reserved", session)
            handoff = self.b.deliver_once(session)
            require(handoff is not None and self.b.verify_delivery(session, handoff) is True,
                    "same-runtime-delivery-unconfirmed")
            self.save(p + ".delivered", handoff)
            return self.finish(p, session, handoff)
        raise Refusal("same-runtime-session-rotation-limit")
