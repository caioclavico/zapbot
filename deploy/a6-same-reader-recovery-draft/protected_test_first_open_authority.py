"""Pre-pairing authority: live book, boot, exact Node and one broker lease.

This is the first-open component of the witness authority, not an installer,
baseline issuer or recovery service. No baseline record is read in this lane.
"""
from contextlib import contextmanager
import os
import socket
import subprocess
import time

import environment_acceptance as a
import protected_test_broker_layout as layout
import protected_test_first_open as first
import protected_test_opener_hook as opener_hook
import protected_test_opener_endpoint_pins as opener_pins
import protected_test_opener_reservation as opener_reserve
import protected_test_supervisor as supervisor
import protected_test_socket_retirement as retirement
import same_node_runtime_binding as native
import test_origin_isolation as isolation


class FirstOpenAuthority:
    def __init__(self,review,book,read_bound_node,verify_unit,broker_class,
                 initial_delivery_class,retire):
        self.review,self.book=review,book
        self.read_bound_node,self.verify_unit=read_bound_node,verify_unit
        self.retire=retire
        self.broker=broker_class(book,self)
        self.delivery=initial_delivery_class(book,self,self.broker)
        self.active=None

    def observe_no_legacy_lane(self):
        isolation.require_no_legacy()
        return True

    def verify_lab_enrollment_authority(self,raw,sig):
        issuer=a.private(a.AUTH/"issuer.pub",4096)
        trust=a.obj(a.private(a.AUTH/"trust.json"))
        a.need(a.sha(issuer)==trust["issuerPublicSha256"],"test-first-authority-issuer-divergent")
        a.verify_signature(raw,sig,issuer)
        return True

    def _admit(self,b):
        r=self.review
        a.need(self.active is None and b["environment"]==r["environment"]=="test" and
               (b["environmentId"],b["generation"],b["originJournalSha256"],b["objectId"],
                b["definitionSha256"],b["openerSession"],b["boot"])==
               (r["environmentId"],r["generation"],r["journalSha256"],r["node"],
                r["definitionSha256"],r["session"],native.boot_id()),
               "test-first-authority-registered-scene-divergent")
        self.active=b

    def open(self,raw,sig):
        self.verify_unit()
        self._admit(first.identity(first.signed(raw)))
        try:
            return first.FirstOpen(self.book,self,self.review["unit"]["sha256"]).open(raw,sig)
        finally:
            self.active=None

    def observe(self,object_id):
        self.verify_unit()
        a.need(object_id==self.review["node"],"test-first-authority-observe-other-node")
        with self.book.lock():
            prior=self.book.get("first."+object_id+".reserved")
            a.need(isinstance(prior,dict) and prior["kind"]==first.KIND,
                   "test-first-authority-no-first-open-booking")
            self._admit(prior["runtime"])
        try:
            return first.FirstOpen(self.book,self,self.review["unit"]["sha256"]).observe(object_id)
        finally:
            self.active=None

    def observe_first_open_binding(self,object_id):
        self.verify_unit()
        self.observe_no_legacy_lane()
        b=self.active
        a.need(self.book.locked and b is not None and b["objectId"]==object_id and
               b["boot"]==native.boot_id(), "test-first-authority-live-binding-divergent")
        row=self.read_bound_node()
        a.need(row["Id"]==object_id and row["Image"]=="sha256:"+b["imageDigest"],
               "test-first-authority-oci-divergent")
        return b

    def observe_exact_test_node(self,b):
        a.need(self.observe_first_open_binding(b["objectId"])==b,
               "test-first-authority-wrong-bound-node")
        return self.read_bound_node()

    def observe_empty_unpaired_test_profile(self,b):
        row=self.observe_exact_test_node(b)
        profile=a.ROOT/"node-session"
        paths=[m for m in row["Mounts"] if m["Destination"]=="/app/.wwebjs_auth_staging"]
        a.need(len(paths)==1 and paths[0]["Source"]==str(profile) and
               paths[0]["RW"] is True and paths[0]["Type"]=="bind" and
               profile.resolve(strict=True)==profile and profile.is_dir() and
               profile.lstat().st_uid==1000,
               "test-first-authority-profile-mount-divergent")
        return not any(profile.iterdir())

    def observe_first_open_capabilities(self,b):
        self.observe_exact_test_node(b)
        a.need(callable(self.retire),"test-first-authority-incomplete-native-providers")
        return {"firstOpenLane":True,"brokerPreparedBeforeStart":True,
                "nativeInitialHandoff":True,"protectedBrokerExit":True,"protectedLocalCommand":True}

    def observe_initial_broker_boundary(self,b):
        row=self.observe_exact_test_node(b)
        first.never_started(row,b)
        a.need(opener_hook.no_live_mount_holder(),"test-first-authority-scope-dependent-live")
        fd=os.open(layout.ROOT,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
        try:
            directory=retirement.pinned_stat(layout.validate_directory(fd))
        finally:
            os.close(fd)
        return {"objectId":b["objectId"],"openerSession":b["openerSession"],"boot":b["boot"],
                "directory":directory,"neverStarted":True,"noDependents":True,"protectedBrokerExitAvailable":True}

    @contextmanager
    def prebind_initial_transport(self,booking):
        self.activate_opener(booking)
        self.observe_registered_initial_opener(booking["runtime"])
        with self.broker.prebind_initial(booking) as lease:
            yield lease
        # Called only after FirstOpen wrote native acceptance, never on an
        # uncertain Engine start or an incomplete descriptor delivery.
        b=booking["runtime"]
        prefix="first."+b["objectId"]
        a.need(self.book.get(prefix+".opened") is not None,
               "test-first-authority-native-acceptance-missing")
        self.book.put(prefix+".broker-voluntarily-closed",{
            "bookingSha256":a.sha(a.enc(booking)),"filesystem":lease._pin})
        self.retire(self.book,self,b,first_open=True)

    def observe_registered_test_opener_contract(self,b):
        self.observe_first_open_binding(b["objectId"])
        base=a.ROOT/"genesis"
        active=base/"current"
        approved=opener_hook.contract.RELEASES/b["generation"]
        a.need(active.is_symlink() and active.resolve(strict=True)==approved,
               "test-first-authority-not-active-test-generation")
        m=a.obj(a.private(approved/"generation-manifest.json"))
        cfg=m["openerContract"]
        u=m["openerUnitSha256"]
        a.need(m["generation"]==b["generation"] and
               a.sha(supervisor.unit_bytes(supervisor.UNIT_DIR/supervisor.OPENER))==u and
               supervisor.unit_ok(supervisor.OPENER),
               "test-first-authority-opener-installed-drift")
        return {k:cfg[k] for k in ("environmentId","generation","journalSha256","node","session")} | {
            "boot":native.boot_id(),"unitSha256":u}

    def observe_exact_registered_opener_unit(self,b):
        cfg=self.observe_registered_test_opener_contract(b)
        state=native.shown_unit()
        a.need(state["MainPID"].isdigit(),"test-first-authority-opener-pid")
        pid=int(state["MainPID"])
        active=state["ActiveState"]=="active"
        if active:
            a.need(pid>1 and native.proc_credentials(pid)==(pid,1000,1000) and
                   native.proc_group(pid)==state["ControlGroup"] and
                   state["ControlGroup"].endswith("/"+supervisor.OPENER),
                   "test-first-authority-opener-cgroup-divergent")
        return {"invocation":state["InvocationID"],"pid":pid,"active":active,
                "unitSha256":cfg["unitSha256"]}

    def activate_opener(self,booking):
        b=booking["runtime"]
        prefix="first."+b["objectId"]
        base=a.ROOT/"genesis"
        inputs=[a.private(base/name,limit) for name,limit in (
            ("first-open-opener-start.json",8192),("first-open-opener-start.sig",128),
            ("first-open-opener-intent.json",16384),("first-open-opener-intent.sig",128))]
        installed=opener_reserve.install_start(self.book,self,booking,*inputs)
        state=native.shown_unit()
        a.need(state["ActiveState"]=="inactive" and state["MainPID"]=="0" and
               self.book.get(prefix+".opener-start-reserved") is None,
               "test-first-authority-opener-start-not-fresh")
        self.book.put(prefix+".opener-start-reserved",{
            "reservationSha256":a.sha(a.enc(installed)),"observeOnlyAfter":True})
        a.need(native.shown_unit()==state,"test-first-authority-opener-start-drift")
        # Exactly one official systemd action. After this reservation, only
        # observations can reconcile a timeout or missing response.
        subprocess.run([supervisor.SYSTEMCTL,"start",supervisor.OPENER],check=True,
                       timeout=10,capture_output=True)
        deadline=time.monotonic()+5
        while True:
            try:
                ready=opener_reserve.observe_birth(self.book,self,booking)
                opener_pins.collect_once(ready["pid"])
                return
            except (OSError,ValueError):
                if time.monotonic()>=deadline:
                    raise ValueError("test-first-authority-opener-unobserved-no-replay") from None
                time.sleep(.1)

    def observe_registered_initial_opener(self,b):
        a.need(self.observe_first_open_binding(b["objectId"])==b,"test-first-authority-opener-binding")
        return opener_reserve.observe_birth(self.book,self,self.book.get("first."+b["objectId"]+".reserved"))

    def observe_durable_initial_listener(self,booking,lease):
        b=booking["runtime"]
        prefix="first."+b["objectId"]
        self.observe_first_open_binding(b["objectId"])
        return (lease.matches_native_handoff() is True and
                lease.getsockopt(socket.SOL_SOCKET,socket.SO_ACCEPTCONN)==1 and
                self.book.get(prefix+".broker-listening")=={
                    "reserveSha256":a.sha(a.enc(booking)),"filesystem":lease._pin,
                    "kernelInode":os.fstat(lease.sock.fileno()).st_ino})

    def initial_one_shot_handoff(self,booking,lease):
        return self.delivery.send(booking,lease)

    def observe_native_first_open(self,booking):
        return self.delivery.observe(booking)

    def observe_exact_broker_binding(self,b,first_open):
        a.need(first_open is True,"test-first-authority-no-recovery-lane")
        return self.observe_first_open_binding(b["objectId"])

    def observe_reviewed_root_directory(self,b):
        self.observe_first_open_binding(b["objectId"])
        fd=os.open(layout.ROOT,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
        try:
            layout.validate_directory(fd)
            return True
        finally:
            os.close(fd)

    def observe_voluntary_broker_exit(self,b,mark):
        self.observe_first_open_binding(b["objectId"])
        prefix="first."+b["objectId"]
        booked=self.book.get(prefix+".reserved")
        return (booked is not None and self.book.get(prefix+".opened") is not None and
                self.book.get(prefix+".broker-voluntarily-closed")=={
                   "bookingSha256":a.sha(a.enc(booked)),"filesystem":mark["filesystem"]})
