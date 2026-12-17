"""Closed test-only actuation component for the protected dispatcher.

No command-line entry, no fallback for unavailable retirement/descriptor
authority. The official package must instantiate it with the verified test
runtime and all certified action providers before even reserving a drain.
"""
import http.client
import os
import grp
import re
import socket
import stat
import subprocess
from pathlib import Path

import environment_acceptance as guard
import origin_readback_adapter as readback
from same_node_dispatcher import ESTEPS

ENGINE=Path("/run/docker.sock")
UNIT="odisseu-a6-test-same-node-dispatcher.service"
FRAGMENT=Path("/etc/systemd/system")/UNIT
SYSTEMCTL="/usr/bin/systemctl"
ID=re.compile(r"[0-9a-f]{64}\Z")
INV=re.compile(r"[0-9a-f]{32}\Z")
BOUNDED=(204,)
CONTRACT="TEST_SAME_NODE_CERTIFIED_ACTUATION_V1"


def valid(rx,text):
    return isinstance(text,str) and rx.fullmatch(text) is not None


def sealed_unit(path,expected):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as stream:
        st=os.fstat(stream.fileno())
        guard.need(stat.S_ISREG(st.st_mode) and st.st_uid==0 and st.st_nlink==1 and
                   stat.S_IMODE(st.st_mode)==0o644 and 0<st.st_size<=32768,
                   "test-actuation-unit-untrusted")
        raw=stream.read(32769)
        guard.need(len(raw)==st.st_size and guard.sha(raw)==expected,
                   "test-actuation-unit-seal-divergent")
        return raw


def service_observation(expected_unit_sha):
    guard.need(os.geteuid()==0 and valid(ID,expected_unit_sha),
               "test-actuation-official-root-unit-required")
    unit=sealed_unit(FRAGMENT,expected_unit_sha)
    invocation=os.environ.get("INVOCATION_ID","")
    guard.need(valid(INV,invocation),"test-actuation-systemd-invocation-missing")
    props=("FragmentPath","DropInPaths","NeedDaemonReload","InvocationID","ControlGroup",
           "MainPID","ActiveState","Restart")
    observed=subprocess.run([SYSTEMCTL,"show",*["--property="+p for p in props],UNIT],
                            timeout=8,capture_output=True,check=True).stdout
    guard.need(len(observed)<4096,"test-actuation-unit-observation-size")
    pairs=[line.split("=",1) for line in observed.decode("utf-8").splitlines() if "=" in line]
    got=dict(pairs)
    guard.need(len(pairs)==len(got) and got.keys()==set(props) and
               got["FragmentPath"]==str(FRAGMENT) and not got["DropInPaths"] and
               got["NeedDaemonReload"]=="no" and got["InvocationID"]==invocation and
               got["MainPID"]==str(os.getpid()) and got["ActiveState"] in {"activating","active"}
               and got["Restart"]=="no","test-actuation-other-systemd-service")
    groups=Path("/proc/self/cgroup").read_text().splitlines()
    guard.need([line[3:] for line in groups if line.startswith("0::")]==[got["ControlGroup"]] and
               got["ControlGroup"].endswith("/"+UNIT) and sealed_unit(FRAGMENT,expected_unit_sha)==unit,
               "test-actuation-service-cgroup-divergent")
    return got


def trusted_engine_peer(pid,uid,gid):
    # Docker in this lab can inherit its listening socket from systemd.
    # PID 1 alone is not authorization: prove both configured unit identities
    # and the *same* listening kernel inode in PID 1 and the real dockerd.
    guard.need(uid==gid==0,"test-engine-nonroot-peer")
    def unit_read(name,*keys):
        command=[SYSTEMCTL,"show","--property="+",".join(keys),name]
        raw=subprocess.run(command,check=True,capture_output=True,text=True,timeout=3).stdout
        pairs=[row.split("=",1) for row in raw.splitlines()]
        fields=dict(pairs)
        guard.need(fields.keys()==set(keys) and len(fields)==len(pairs),
                   "test-engine-unit-observation-shape")
        return fields
    svc=unit_read("docker.service","MainPID","ActiveState","LoadState","DropInPaths")
    proc=int(svc["MainPID"])
    guard.need(proc>1 and svc["LoadState"]=="loaded" and svc["ActiveState"]=="active" and
               not svc["DropInPaths"] and Path(f"/proc/{proc}/exe").resolve(strict=True) in
               {Path("/usr/sbin/dockerd"),Path("/usr/bin/dockerd")},
               "test-engine-daemon-not-protected")
    guard.need(pid==1 and Path("/proc/1/comm").read_text().strip()=="systemd",
               "test-engine-peer-not-daemon-or-systemd")
    u=unit_read("docker.socket","LoadState","ActiveState","Listen","Triggers","DropInPaths")
    guard.need(u["LoadState"]=="loaded" and u["ActiveState"]=="active" and
               u["Triggers"]=="docker.service" and not u["DropInPaths"] and
               u["Listen"] in {"/run/docker.sock (Stream)","/var/run/docker.sock (Stream)"},
               "test-engine-systemd-activation-unit-divergent")
    kernel=set()
    for line in Path("/proc/net/unix").read_text().splitlines()[1:]:
        v=line.split()
        if len(v)==8 and v[-1] in ("/run/docker.sock","/var/run/docker.sock") and v[3]=="00010000" and v[4]=="0001":
            kernel.add(v[6])
    def owns(pid_):
        available=set()
        for d in Path("/proc",str(pid_),"fd").iterdir():
            try:
                f=os.readlink(d)
            except FileNotFoundError:
                continue
            if f.startswith("socket:[") and f.endswith("]"):
                available.add(f[8:-1])
        return kernel<=available
    guard.need(len(kernel)==1 and owns(1) and owns(proc) and
               unit_read("docker.service","MainPID","ActiveState","LoadState","DropInPaths")==svc,
               "test-engine-systemd-listener-transfer-unproven")
    return True


class _UnixEngine(http.client.HTTPConnection):
    def __init__(self): super().__init__("localhost",timeout=10)
    def connect(self):
        before=ENGINE.lstat()
        expected_group=grp.getgrnam("docker").gr_gid
        guard.need(ENGINE==Path("/run/docker.sock") and before.st_uid==0 and before.st_gid==expected_group and
                   stat.S_IMODE(before.st_mode)==0o660 and before.st_nlink==1,
                   "test-engine-signed-host-socket-owner-or-mode")
        guard.need(ENGINE.resolve(strict=True)==ENGINE and stat.S_ISSOCK(before.st_mode) and
                   before.st_uid==0 and not before.st_mode & 0o002,"test-actuation-docker-socket-untrusted")
        target=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
        try:
            target.settimeout(self.timeout)
            target.connect(str(ENGINE))
            import struct
            pid,uid,gid=struct.unpack("3i",target.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
            guard.need(trusted_engine_peer(pid,uid,gid),"test-actuation-docker-peer-untrusted")
            after=ENGINE.lstat()
            guard.need(
                       (after.st_dev,after.st_ino,after.st_mode,after.st_uid,after.st_gid,after.st_ctime_ns)==
                       (before.st_dev,before.st_ino,before.st_mode,before.st_uid,before.st_gid,before.st_ctime_ns),
                       "test-actuation-docker-peer-untrusted")
        except BaseException:
            target.close()
            raise
        self.sock=target


def exact_route(step,object_id):
    guard.need(valid(ID,object_id) and step in {"drain","start"},
               "test-actuation-engine-operation-denied")
    return "/containers/"+object_id+("/kill?signal=SIGTERM" if step=="drain" else "/start")


def emit_engine_request(step,object_id):
    """One Engine API request only; a broken response never triggers retry."""
    route=exact_route(step,object_id)
    conn=_UnixEngine()
    try:
        conn.request("POST",route,body=b"",headers={"Content-Length":"0","Connection":"close"})
        result=conn.getresponse()
        guard.need(result.status in BOUNDED and result.read(257)==b"",
                   "test-actuation-engine-result-unknown")
    finally:
        conn.close()


def validate_dispatch_state(step, observed):
    state=observed["State"]
    guard.need(not any(state.get(flag) for flag in ("Restarting","Paused","OOMKilled","Dead","Error"))
               and observed["HostConfig"]["RestartPolicy"]["Name"]=="no",
               "test-actuation-node-state-unsafe")
    if step=="drain":
        guard.need(state["Running"] is True and state["Status"]=="running"
                   and type(state["Pid"]) is int and state["Pid"]>1,
                   "test-actuation-node-not-running")
    elif step=="start":
        guard.need(state["Running"] is False and state["Status"]=="exited" and
                   state["Pid"]==0 and state["ExitCode"]==0,"test-actuation-node-exit-unproved")
    else:
        raise ValueError("test-actuation-engine-operation-denied")


def scene_stable(operations,identity):
    observed=operations.observe_exact_registration(identity["attempt"])
    guard.need(observed==identity and identity.get("environment")=="test",
               "test-actuation-cross-environment-or-host")
    return observed


class SealedBooking:
    """Actuator-only readback of the dispatcher's existing durable reservation."""
    def __init__(self,book):
        self.book=book

    def held_for_this_process(self):
        return self.book.locked is True

    @staticmethod
    def prefix(step,reserve):
        a=reserve["attempt"]
        guard.need(step in ESTEPS and valid(ID,a),"test-actuation-booking-key-invalid")
        return f"attempt.{a}.step.{step}"

    def read_exact_reservation(self,step,reserve):
        return self.book.get(self.prefix(step,reserve)+".reserved")==reserve

    def consume_dispatch_slot_once(self,step,reserve):
        p=self.prefix(step,reserve)
        guard.need(self.read_exact_reservation(step,reserve) and
                   self.book.get(p+".dispatch-consumed") is None and
                   self.book.get(p+".confirmed") is None and self.book.get(p+".uncertain") is None,
                   "test-actuation-dispatch-slot-already-used")
        self.book.put(p+".dispatch-consumed",{"reservationSha256":guard.sha(guard.enc(reserve)),
                                               "observeOnlyAfter":True})
        return True


class Actuation:
    def __init__(self, *, operations, unit_sha, booking):
        self.o,self.unit_sha,self.booking=operations,unit_sha,booking

    def compatible(self):
        # Closed official object. A partial backend may not advertise/test only
        # TERM/start and discover later that safe completion is impossible.
        value=self.o.observe_installed_certified_services()
        guard.need(value=={"schema":CONTRACT,"mode":"test","stages":list(ESTEPS),
                           "exactEndpointRetirement":True,"nativeDeliveryProducer":True,
                           "durableObservedCompletion":True,"sameInstanceActivation":True},
                   "test-actuation-certified-retirement-or-delivery-unavailable")
        service_observation(self.unit_sha)
        return True

    def dispatch_once(self,step,reserve,witness):
        self.compatible()
        guard.need(step in ESTEPS and self.booking.held_for_this_process() is True,
                   "test-actuation-booking-required")
        m=reserve["runtime"]
        guard.need((reserve["attempt"],reserve["step"],reserve["preconditionSha256"])==
                   (m["attempt"],step,guard.sha(guard.enc(witness))) and
                   self.booking.read_exact_reservation(step,reserve) is True and
                   self.booking.consume_dispatch_slot_once(step,reserve) is True,
                   "test-actuation-reservation-divergent-or-replayed")
        scene_stable(self.o,m)
        predicate=self.o.observe_step_precondition(step,m)
        guard.need(predicate==witness and predicate["safe"] is True,
                   "test-actuation-pre-dispatch-drift")
        if step=="drain" or step=="start":
            row=self.o.observe_docker_same_object(m)
            guard.need(row["Id"]==m["objectId"] and row["Image"]=="sha256:"+m["imageDigest"] and
                       self.o.complete_definition_sha256(row)==m["definitionSha256"],
                       "test-actuation-node-definition-divergent")
            readback.require_durable_maintenance(row)
            validate_dispatch_state(step,row)
            if step=="start":
                guard.need(self.o.observe_durable_voluntary_exit(m) is True and
                           self.o.observe_retired_both_original_endpoints(m) is True and
                           self.o.observe_no_live_dependents_or_descriptors(m) is True,
                           "test-actuation-same-node-restart-preconditions")
            guard.need(scene_stable(self.o,m)==m and self.o.observe_docker_same_object(m)==row,
                       "test-actuation-engine-pre-dispatch-drift")
            emit_engine_request(step,m["objectId"])
            return
        if step in {"retire-reader","retire-claim"}:
            guard.need(self.o.observe_durable_voluntary_exit(m) is True and
                       self.o.observe_no_live_dependents_or_descriptors(m) is True,
                       "test-actuation-socket-retirement-preconditions")
            # Never unlink here; only a certified independently guarded
            # handler that rechecks that exact pinned inode under its own lock.
            self.o.retire_one_bound_endpoint_via_registered_service(step,reserve,witness)
            return
        guard.need(self.o.observe_same_runtime_started(m) is True and
                   self.o.observe_protected_opener_and_session(m) is True,
                   "test-actuation-descriptor-preconditions")
        self.o.deliver_once_via_registered_native_service(reserve,witness)
