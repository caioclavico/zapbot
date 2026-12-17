"""Test-only native SCM_RIGHTS send and independent receiver confirmation."""
import array
import os
from protected_test_native_broker import socket_pin
import socket
import stat
from pathlib import Path

import environment_acceptance as a
import same_node_dispatcher as dispatcher
import same_node_runtime_binding as native
import protected_test_broker_layout as layout

HANDOFF = str(layout.HANDOFF)
BOOTSTRAP = "/app/scripts/lib/docker-scope-bootstrap"
NODE = "/usr/local/bin/node"


def incarnation(pid):
    raw = Path(f"/proc/{pid}/stat").read_text()
    _, tail = raw.rsplit(") ", 1)
    ticks = tail.split()[19]
    a.need(ticks.isdigit() and int(ticks) > 0, "test-fd-process-birth-unavailable")
    return ticks


def fd_inode(pid, fd):
    value = os.readlink(f"/proc/{pid}/fd/{fd}")
    a.need(value.startswith("socket:[") and value.endswith("]") and value[8:-1].isdigit(),
           "test-fd-receiver-file-not-socket")
    return int(value[8:-1])


class NativeDelivery:
    def __init__(self, book, observer):
        self.book, self.observer = book, observer

    def binding(self, runtime):
        self.observer.verify_binding()
        r = self.observer.record
        a.need(runtime["environment"] == "test" and all(runtime[k] == r[k] for k in (
            "environmentId","generation","attempt","objectId","imageDigest","definitionSha256",
            "scopeSha256","scopeCount","waSessionSha256","boot"))
            and runtime["journalSha256"] == r["originJournalSha256"]
            and runtime["session"] == r["scopeSession"], "test-fd-session-divergent")
        node = self.observer.node()
        layout.validate_handoff_mount(node["Mounts"])
        state = node["State"]
        pid = r["receiverPid"]
        a.need(state["Running"] is True and state["Pid"] == pid and
               state["StartedAt"] == r["nodeStart"] and
               node["Config"].get("Entrypoint") == [BOOTSTRAP] and not node["Config"].get("Cmd") and
               native.proc_credentials(pid) == (pid, 1000, 1000), "test-fd-node-incarnation-divergent")
        opener = self.observer.opener_state()
        return {"receiverPid":pid,"procBirth":incarnation(pid),"nodeStart":state["StartedAt"],
                "nodeCgroup":native.proc_group(pid),"openerInvocation":opener["InvocationID"],
                "openerPid":r["openerPid"]}

    def step_path(self, reserve):
        runtime = reserve["runtime"]
        a.need(self.book.locked and reserve["step"] == "deliver" and
               reserve["attempt"] == runtime["attempt"] and a.HEX.fullmatch(reserve["attempt"]),
               "test-fd-lock-or-attempt")
        k = "attempt." + reserve["attempt"] + ".step.deliver"
        a.need(self.book.get(k + ".reserved") == reserve, "test-fd-reservation-absent")
        return k

    def send(self, reserve, witness, broker, endpoint):
        k = self.step_path(reserve)
        runtime = reserve["runtime"]
        a.need(self.book.get(k+".native-send") is None and
               a.sha(a.enc(witness)) == reserve["preconditionSha256"],
               "test-fd-send-replayed-or-witness-divergent")
        scene = self.binding(runtime)
        pid = scene["receiverPid"]
        a.need(os.geteuid() == os.getegid() == 0 and
               os.readlink(f"/proc/{pid}/exe") == BOOTSTRAP and
               broker.matches_native_handoff() is True and
               broker.getsockopt(socket.SOL_SOCKET,socket.SO_TYPE) == socket.SOCK_SEQPACKET and
               endpoint.getsockname() == native.SOCKET and
               endpoint.getsockopt(socket.SOL_SOCKET,socket.SO_TYPE) == socket.SOCK_STREAM and
               endpoint.getsockopt(socket.SOL_SOCKET,socket.SO_ACCEPTCONN) == 1,
               "test-fd-native-listener-divergent")
        broker_stat = Path(HANDOFF).lstat()
        endpoint_stat = os.fstat(endpoint.fileno())
        a.need(stat.S_ISSOCK(broker_stat.st_mode) and broker_stat.st_uid == 0 and
               broker_stat.st_gid == 1000 and broker_stat.st_nlink == 1 and
               stat.S_IMODE(broker_stat.st_mode) == 0o660 and
               stat.S_ISSOCK(endpoint_stat.st_mode), "test-fd-native-socket-untrusted")
        broker.settimeout(2)
        peer, _ = broker.accept()
        with peer:
            peer.settimeout(2)
            credentials = peer.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,native.CRED.size)
            a.need(native.CRED.unpack(credentials) == (pid,1000,1000) and peer.recv(2) == b"S",
                   "test-fd-native-peer-divergent")
            a.need(self.binding(runtime) == scene and os.readlink(f"/proc/{pid}/exe") == BOOTSTRAP and
                   socket_pin(Path(HANDOFF).lstat()) == socket_pin(broker_stat) and
                   socket_pin(os.fstat(endpoint.fileno())) == socket_pin(endpoint_stat),
                   "test-fd-native-peer-drift")
            # Durable before sendmsg. Never record the syscall as receiver success.
            self.book.put(k+".native-send",{"reserveSha256":a.sha(a.enc(reserve)),
                           "session":runtime["session"],"scene":scene,
                           "listenerKernelInode":endpoint_stat.st_ino})
            n = peer.sendmsg([b"L"],[(socket.SOL_SOCKET,socket.SCM_RIGHTS,
                                      array.array("i",[endpoint.fileno()]))])
            if n != 1:
                raise dispatcher.Pending("test-fd-send-indeterminate-no-replay")

    def observe(self, reserve):
        k = self.step_path(reserve)
        mark = self.book.get(k+".native-send")
        if mark is None:
            return None
        runtime = reserve["runtime"]
        scene = self.binding(runtime)
        a.need(mark["reserveSha256"] == a.sha(a.enc(reserve)) and
               mark["session"] == runtime["session"] and mark["scene"] == scene,
               "test-fd-receiver-session-divergent")
        pid = scene["receiverPid"]
        try:
            if (os.readlink(f"/proc/{pid}/exe") != NODE or
                    fd_inode(pid,3) != mark["listenerKernelInode"]):
                return None
            r1,r2 = self.observer.authenticated_scope_twice(reserve["attempt"])
            a.need(self.binding(runtime) == scene and fd_inode(pid,3) == mark["listenerKernelInode"]
                   and r1["readId"] != r2["readId"] and all(x["authenticated"] is True and
                      (x["session"],x["count"],x["scopeSha256"],x["waSessionSha256"],x["pairingRequired"]) ==
                      (runtime["session"],runtime["scopeCount"],runtime["scopeSha256"],runtime["waSessionSha256"],False)
                      for x in (r1,r2)),
                   "test-fd-receiver-readback-divergent")
        except (OSError, ValueError, TimeoutError):
            return None
        # The independent observations confirm the same receiver. Persist once,
        # because HMAC round IDs change on each read.
        fact = {"attempt":reserve["attempt"],"step":"deliver","session":runtime["session"],
                "evidenceSha256":a.sha(a.enc({"receiver":mark,"scope":runtime["scopeSha256"],
                                                "count":runtime["scopeCount"],"waSessionSha256":runtime["waSessionSha256"]}))}
        return fact
