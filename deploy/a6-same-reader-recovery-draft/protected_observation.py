"""Read-only reconciliation for one enrolled same-runtime Node.

This layer cannot dispatch a signal, start a container, remove a socket or clear
a marker. The protected adapter supplies the official guard and observations.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import re
import time


CID = re.compile(r"[0-9a-f]{64}\Z")
DIG = re.compile(r"sha256:[0-9a-f]{64}\Z")


@dataclass(frozen=True)
class Pin:
    cid: str
    image: str
    definition: str
    boot: str
    started_at: str


@dataclass(frozen=True)
class TermReservation:
    issued_ns: int
    prior_marker: tuple | None


def timestamp(value):
    try:
        t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError, AttributeError):
        return None
    return t if t.tzinfo is not None and t.year > 1970 else None


class Observations:
    """A callback may be bound only to a readonly engine request by the caller."""

    def __init__(self, *, pin, docker_read, definition, boot_read, guard,
                 maintenance_read, explicit_ready, clock=time.time_ns):
        if (not isinstance(pin, Pin) or not CID.fullmatch(pin.cid)
                or not DIG.fullmatch(pin.image) or not CID.fullmatch(pin.definition)
                or timestamp(pin.started_at) is None):
            raise ValueError("same-reader-invalid-observation-pin")
        self.pin, self.docker_read, self.definition = pin, docker_read, definition
        self.boot_read, self.guard, self.maintenance_read = boot_read, guard, maintenance_read
        self.explicit_ready, self.clock = explicit_ready, clock

    def state(self):
        if self.guard() is not True or self.boot_read() != self.pin.boot:
            raise ValueError("same-reader-observation-fence")
        obj = self.docker_read(self.pin.cid)
        if ((obj["Id"], obj["Image"], self.definition(obj)) !=
                (self.pin.cid, self.pin.image, self.pin.definition)
                or obj["HostConfig"]["RestartPolicy"]["Name"] != "no"
                or self.guard() is not True or self.boot_read() != self.pin.boot):
            raise ValueError("same-reader-object-definition-divergent")
        return obj

    def voluntary_exit(self, reservation):
        if (not isinstance(reservation, TermReservation)
                or type(reservation.issued_ns) is not int
                or not 0 < reservation.issued_ns <= self.clock()):
            raise ValueError("same-reader-term-reservation-invalid")
        obj = self.state()
        s = obj["State"]
        status = s.get("Status")
        if s["StartedAt"] != self.pin.started_at:
            raise ValueError("same-reader-term-incarnation-divergent")
        if status != "exited" or s["Running"] is not False:
            return None
        finished = timestamp(s.get("FinishedAt"))
        start = timestamp(s.get("StartedAt"))
        if (finished is None or start is None or finished <= start or
                s.get("ExitCode") != 0 or s.get("Pid") != 0 or
                any(s.get(k) for k in ("OOMKilled", "Error", "Restarting", "Dead", "Paused"))):
            return None
        try:
            stamp, phase = self.maintenance_read(obj)
        except FileNotFoundError:
            return None
        ms = int(finished.timestamp() * 1000)
        qt = timestamp(phase.get("quiescentAt"))
        if (type(stamp) is not tuple or len(stamp) != 3 or stamp == reservation.prior_marker
                or stamp[2] < reservation.issued_ns or phase.get("phase") != "quiescent"
                or qt is None or int(qt.timestamp()*1000) * 1000000 + 1000000 < reservation.issued_ns
                or ms * 1000000 + 1000000 < reservation.issued_ns
                or self.state()["State"] != s):
            return None
        return {"startedAt": self.pin.started_at, "finishedAt": s["FinishedAt"],
                "markerStamp": list(stamp), "exitCode": 0}

    def started_incarnation(self, reserved_at_ns, observed_boot):
        if (type(reserved_at_ns) is not int or not 0 < reserved_at_ns <= self.clock()
                or observed_boot != self.pin.boot):
            raise ValueError("same-reader-start-reservation-invalid")
        s = self.state()["State"]
        stamp = timestamp(s.get("StartedAt"))
        if (stamp is None or stamp <= timestamp(self.pin.started_at)
                or int(stamp.timestamp()*1000) * 1000000 + 1000000 < reserved_at_ns
                or s["Running"] is not True or type(s["Pid"]) is not int or s["Pid"] <= 1
                or s.get("Restarting") or s.get("Paused") or self.state()["State"] != s):
            return None
        # A new incarnation is not a descriptor receipt or a health receipt.
        return {"startedAt": s["StartedAt"], "pid": s["Pid"], "boot": observed_boot}

    def authenticated_health_twice(self, *, delivery, verify_delivery, read_scope, scope_commitment):
        if not CID.fullmatch(scope_commitment) or verify_delivery(delivery) is not True:
            raise ValueError("same-reader-descriptor-unconfirmed")
        before = self.state()["State"]
        if self.explicit_ready(before) is not True:
            raise ValueError("same-reader-whatsapp-or-chromium-unproved")
        pin = (before.get("Pid"), before.get("StartedAt"))
        first = read_scope(pin)
        second = read_scope(pin)
        expected = {"scopeCount": 10, "scopeSha256": scope_commitment}
        after = self.state()["State"]
        if (first != expected or second != expected
                or (after.get("Pid"), after.get("StartedAt")) != pin
                or self.explicit_ready(after) is not True or verify_delivery(delivery) is not True):
            raise ValueError("same-reader-authenticated-scope-unproved")
        return {"ready": True, "chromium": True, "count": 10, "scope": scope_commitment}
