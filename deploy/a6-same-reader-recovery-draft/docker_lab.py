"""Docker-only lab; scope, listener ownership and WhatsApp are fixtures."""
import hashlib
import json
import subprocess
import time
import uuid

from recovery import Plan, Recovery
from test_recovery import Crash, Fixture, Journal


IMAGE = "python:3.12-bookworm"
PROGRAM = ("import signal,time,sys\n"
           "signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))\n"
           "print('fixture-started',flush=True)\n"
           "while True: time.sleep(0.2)\n")


def docker(*args):
    return subprocess.check_output(["docker", *args], timeout=20, text=True).strip()


def wait(fn):
    end = time.monotonic() + 12
    while time.monotonic() < end:
        if ans := fn():
            return ans
        time.sleep(.1)
    raise RuntimeError("fixture-timeout")


class RealDocker(Fixture):
    def __init__(self, uid):
        super().__init__()
        self.name = "a6-same-runtime-test-" + uid
        image = json.loads(docker("image", "inspect", IMAGE))[0]["Id"]
        self.cid = docker("create", "--pull=never", "--name", self.name,
                          "--label", "odisseu.test.same-runtime=" + uid,
                          "--network", "none", "--cap-drop", "ALL",
                          "--security-opt", "no-new-privileges",
                          "--pids-limit", "32", "--memory", "128m",
                          "--read-only", image, "python", "-u", "-c", PROGRAM)
        self.ready_count = 0
        self.launch()
        n = self.node()
        self.plan = Plan(self.plan.transaction, n["id"], n["definition"],
                         n["image"], self.plan.scope, n["boot"], n["started"],
                         self.plan.endpoints)

    def row(self):
        a = json.loads(docker("inspect", "--type", "container", self.cid))[0]
        assert a["Id"] == self.cid and a["Name"] == "/" + self.name
        assert a["Config"]["Labels"]["odisseu.test.same-runtime"] == self.name.rsplit("-", 1)[-1]
        assert a["HostConfig"]["NetworkMode"] == "none" and not a["Mounts"]
        return a

    def launch(self):
        assert not self.row()["State"]["Running"]
        docker("start", self.cid)
        self.ready_count += 1
        wait(lambda: docker("logs", self.cid).splitlines().count("fixture-started") == self.ready_count)

    def node(self):
        a = self.row()
        definition = hashlib.sha256(json.dumps([a["Config"], a["HostConfig"]],
                                               sort_keys=True).encode()).hexdigest()
        return dict(id=a["Id"], definition=definition, image=a["Image"].removeprefix("sha256:"),
                    boot="docker-fixture", started=a["State"]["StartedAt"], running=a["State"]["Running"])

    def request_voluntary_drain(self, started):
        assert self.node()["running"] and self.node()["started"] == started
        self.term.append(started)
        docker("kill", "--signal=SIGTERM", self.cid)

    def await_voluntary_exit(self, started):
        a = wait(lambda: (v if (v := self.row())["State"]["Status"] == "exited" else None))
        s = a["State"]
        assert s["ExitCode"] == 0 and s["StartedAt"] == started and not s["OOMKilled"]
        return self.witness.setdefault(started, ["graceful", started, 0])

    def dependents_absent(self):
        return not self.node()["running"]

    def start_same_object(self, session):
        self.starts.append((self.cid, session))
        self.launch()
        if not hasattr(self, "incarnations"):
            self.incarnations = {}
        self.incarnations[session] = self.node()["started"]

    def verify_start(self, session, row):
        return row["running"] and self.incarnations.get(session) == row["started"]

    def deliver_once(self, session):
        assert session not in self.sends and self.verify_start(session, self.node())
        self.sends.append(session)
        self.confirmed = [session, self.node()["started"]]
        return self.confirmed

    def verify_delivery(self, session, handoff):
        return handoff == [session, self.node()["started"]] and self.node()["running"]

    def cleanup(self):
        if self.node()["running"]:
            started = self.node()["started"]
            self.request_voluntary_drain(started)
            self.await_voluntary_exit(started)
        docker("rm", self.cid)


def scenario(cut, expected_session):
    b = RealDocker(uuid.uuid4().hex)
    j = Journal()
    try:
        def checkpoint(key):
            if key == cut:
                raise Crash(key)
        if cut is not None:
            try:
                Recovery(b.plan, j, b, checkpoint).run()
            except Crash:
                pass
            else:
                raise AssertionError("checkpoint not reached")
        assert Recovery(b.plan, j, b).run() == "complete"
        assert b.node()["running"] and b.node()["definition"] == b.plan.definition
        assert all(cid == b.cid for cid, _ in b.starts)
        assert b.sends == [expected_session] and len(b.removals) == 2
        assert b.marker is None and all(x[2] == 0 for x in b.witness.values())
    finally:
        b.cleanup()
    return {"case": cut or "no-interruption", "sameObject": True, "sameDefinition": True,
            "voluntaryExitCode": 0, "containerCleanedWithoutForce": True,
            "whatsAppChromiumScopeAndHandoff": "simulated"}


if __name__ == "__main__":
    for cut, outcome in [(None, "session-0"), ("original.exit", "session-0"),
                         ("round.0.delivery-reserved", "session-1")]:
        print(json.dumps(scenario(cut, outcome)), flush=True)
