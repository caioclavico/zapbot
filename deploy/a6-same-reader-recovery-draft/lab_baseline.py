"""Private baseline for a lab recovery. Never contains raw group identifiers."""
import re
from recovery import Recovery, require

def checked_pair(pair):
    a, b = pair
    require(a == b and type(a) is dict and set(a) == {"ready","chromium","count","scope"}
            and a["ready"] is True and a["chromium"] is True
            and type(a["count"]) is int and 1 <= a["count"] <= 300
            and isinstance(a["scope"], str) and re.fullmatch("[a-f0-9]{64}", a["scope"]),
            "lab-scope-pair-unproved")
    return a

class LabRecovery(Recovery):
    """Only an isolated adapter may invoke this path; never production dispatch."""
    def run(self):
        require(self.b.isolated_read_only_lab(self.plan) is True, "lab-scope-isolation-unproved")
        baseline = self.j.get("lab.baseline")
        if baseline is None:
            n = self.fence()
            require(self.j.get("original.term") is None and n["running"] is True
                    and n["started"] == self.plan.original_start, "lab-scope-baseline-too-late")
            baseline = checked_pair(self.b.authenticated_original_twice())
            require(baseline["scope"] == self.plan.scope, "lab-scope-plan-divergent")
            self.save("lab.baseline", baseline)
        require(checked_pair((baseline, baseline))["scope"] == self.plan.scope,
                "lab-scope-record-divergent")
        return super().run()

    def finish(self, prefix, session, handoff):
        require(self.b.verify_delivery(session, handoff) is True, "same-runtime-delivery-not-live")
        actual = checked_pair(self.b.authenticated_health_twice(session))
        require(actual == self.j.get("lab.baseline") and
                self.b.verify_delivery(session, handoff) is True, "lab-scope-baseline-mismatch")
        self.save("outcome", {"session": session, "scopeCount": actual["count"]})
        self.b.complete_marker(self.plan)
        return "complete"
