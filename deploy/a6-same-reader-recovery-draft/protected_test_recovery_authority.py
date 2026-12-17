"""Concrete test dispatcher wiring; registration still requires the official proof sealer."""
from contextlib import contextmanager
import os

import environment_acceptance as a
import protected_test_broker_layout as layout
import protected_test_broker_writer_fence as broker_fence
import protected_test_early_recovery as early
import protected_test_recovery_control_service as commands
import protected_test_recovery_opener_hook as rotation
import protected_test_recovery_restart as restart
import protected_test_renewal_dispatch_bridge as renewal_bridge
import protected_test_runtime_renewal as renewal
import same_node_dispatcher as control
import same_node_native_delivery as native_fd
import same_node_runtime_binding as runtime
import protected_test_socket_retirement as sockets


class RecoveryAuthority:
    def __init__(self,*,review,book,read_bound_node,verify_unit,verify_issuer,old_observer,
                 issuer,transport_class,broker_class,delivery_class,proof_sealer):
        self.review,self.book=review,book
        self.read_bound_node,self.verify_unit=read_bound_node,verify_unit
        self.verify_lab_enrollment_authority=verify_issuer
        self.old_observer=old_observer
        self.base=a.ROOT/"genesis"
        self.unit_sha=review["unit"]["sha256"]
        self.dispatcher=control.Dispatcher(book,self)
        self.bridge=renewal_bridge.RenewalBridge(self.dispatcher,self.base,issuer)
        self.early=early.EarlyRecovery(book,self,self.bridge)
        self.transport_class,self.broker_class,self.delivery_class=transport_class,broker_class,delivery_class
        self.proof_sealer=proof_sealer
        self.active,self.late=None,None

    @contextmanager
    def bind_attempt(self,b):
        self.verify_unit()
        r=self.review
        a.need(self.active is None and b["environment"]==r["environment"]=="test" and
               (b["environmentId"],b["generation"],b["journalSha256"],b["objectId"],
                b["definitionSha256"],b["boot"])==
               (r["environmentId"],r["generation"],r["journalSha256"],r["node"],
                r["definitionSha256"],runtime.boot_id()) and b["session"]!=r["session"],
               "test-authority-recovery-boundary-divergent")
        self.active=b
        try:
            if self.late is None or (self.late.transport.binding is None and self.late_attempt!=b["attempt"]):
                self.late=restart.RestartAndDelivery(self.book,self,self.bridge,self.transport_class,
                    self.broker_class,self.delivery_class,b["attempt"])
                self.late_attempt=b["attempt"]
            a.need(self.late_attempt==b["attempt"],"test-authority-foreign-live-broker")
            yield
        finally:
            self.active=None

    @contextmanager
    def reopen_registered(self,attempt):
        with self.book.lock():
            _,m=self.dispatcher.load(attempt)
        with self.bind_attempt(control.identity(m)):
            yield

    @property
    def transport(self):
        return self.late.transport

    def recovery_operation_lock(self,attempt):
        a.need(self.active is not None and self.active["attempt"]==attempt,
               "test-authority-recovery-lock-other-attempt")
        return commands.operation_lock(self.book)

    def observe_no_legacy_lane(self):
        self.verify_unit()
        return True

    def observe_exact_registration(self,attempt):
        b=self.active
        a.need(self.book.locked and b is not None and b["attempt"]==attempt and
               runtime.boot_id()==b["boot"] and self.observe_no_legacy_lane(),
               "test-authority-no-active-recovery-binding")
        row=self.read_bound_node()
        a.need(row["Id"]==b["objectId"] and row["Image"]=="sha256:"+b["imageDigest"] and
               runtime.readback.definition_digest(row)==b["definitionSha256"],
               "test-authority-recovery-node-drift")
        raw,original=renewal.signed_original(self.base,self.bridge.issuer)
        a.need(all(original[k]==b[k] for k in ("environmentId","objectId","imageDigest","definitionSha256",
                     "scopeCount","scopeSha256","waSessionSha256","generation","boot")) and
               original["originJournalSha256"]==b["journalSha256"] and
               original["attempt"]!=attempt and original["scopeSession"]!=b["session"],
               "test-authority-recovery-original-baseline-divergent")
        return b

    def observe_locked_test_binding(self):
        a.need(self.active is not None,"test-authority-recovery-no-bound-attempt")
        return self.observe_exact_registration(self.active["attempt"])

    def observe_test_actuation_enabled(self):
        self.observe_locked_test_binding()
        return True

    def observe_exact_test_node(self,b):
        a.need(self.observe_locked_test_binding()==b,"test-authority-node-foreign-binding")
        return self.read_bound_node()

    def observe_step_precondition(self,step,b):
        p="attempt."+b["attempt"]
        if step=="drain" and self.book.get(p+".drain-witness") is None:
            self.early.capture_before_drain(b,self.old_observer())
        if step=="retire-reader" and self.book.get(p+".step.retire-reader.reserved") is None:
            self.early.close_old_opener_if_needed(b)
        return (self.late if step in {"start","deliver"} else self.early).precondition(step,b)

    def dispatch_once(self,step,reserve,witness):
        return (self.late if step in {"start","deliver"} else self.early).dispatch(step,reserve,witness)

    def observe_step_result(self,step,reserve):
        return (self.late if step in {"start","deliver"} else self.early).result(step,reserve)

    def _tickets(self,b,names):
        a.need(self.observe_locked_test_binding()==b,"test-authority-foreign-ticket")
        folder=self.base/"test-recovery-tickets"/b["attempt"]
        a.private_dir(folder)
        return tuple(a.private(folder/n,limit) for n,limit in names)

    def read_signed_prior_opener_stop(self,b):
        return self._tickets(b,(("prior-stop.json",8192),("prior-stop.sig",128),
                               ("prior-stop-intent.json",16384),("prior-stop-intent.sig",128)))

    def observe_both_exact_retirements(self,b):
        return self.early.observe_retired_both_original_endpoints(b)

    def observe_ended_test_opener(self,b):
        p="attempt."+b["attempt"]
        fact=self.book.get(p+".opener-retired-boundary")
        a.need(isinstance(fact,dict) and fact["boot"]==b["boot"],
               "test-authority-retired-opener-not-observed")
        return fact

    def observe_mixed_opener_markers(self,b):
        selected=[os.path.lexists(p) for p in (rotation.SELECTION,rotation.INTENT,rotation.SIGNATURE)]
        if not any(selected):
            return False
        if not all(selected):
            return True
        sel=renewal.current_selection(self.base)
        return (sel["attempt"],sel["session"])!=(b["attempt"],b["session"])

    def observe_test_opener_inactive(self,b):
        self.observe_locked_test_binding()
        state=runtime.shown_unit()
        return state["ActiveState"]=="inactive" and state["MainPID"]=="0"

    def observe_registered_test_opener_contract(self,b):
        fact=self.observe_ended_test_opener(b)
        return {"environmentId":b["environmentId"],"generation":b["generation"],
                "journalSha256":b["journalSha256"],"node":b["objectId"],
                "unitSha256":fact["unitSha256"],"session":fact["session"]}

    def observe_exact_registered_opener_unit(self,b):
        self.observe_locked_test_binding()
        state=runtime.shown_unit()
        gen=rotation.rotate.hook.contract.RELEASES/b["generation"]
        m=a.obj(a.private(gen/"generation-manifest.json",262144))
        unit=rotation.rotate.hook.supervisor.unit_bytes(rotation.rotate.hook.supervisor.UNIT_DIR/
                                                       rotation.rotate.hook.supervisor.OPENER)
        pid=int(state["MainPID"])
        a.need(a.sha(unit)==m["openerUnitSha256"] and runtime.proc_group(pid)==state["ControlGroup"],
               "test-authority-new-opener-unit-or-pid-divergent")
        return {"pid":pid,"invocation":state["InvocationID"],"active":state["ActiveState"]=="active",
                "unitSha256":m["openerUnitSha256"]}

    def rotate_opener_once_or_observe(self,attempt):
        b=self.observe_exact_registration(attempt)
        p="attempt."+attempt
        if self.book.get(p+".opener-rotation.start-reserved") is not None:
            live=self.observe_exact_registered_opener_unit(b)
            if not live["active"] or not rotation.marker_name("birth",attempt,b["session"]).is_file():
                raise control.Pending("test-authority-rotation-start-outcome-observe-only")
            return
        a.need(self.early.observe_registered_opener_exit(b) and self.observe_both_exact_retirements(b),
               "test-authority-before-rotation-retirement-unproved")
        old=self.book.get(p+".older-runtime")
        exited=a.private(self.base/("opener-exit-"+old["session"]+".json"))
        prior={k:old[k] for k in ("boot","unitSha256","invocation","session","birthSha256")}
        prior["exitSha256"]=a.sha(exited)
        existing=self.book.get(p+".opener-retired-boundary")
        if existing is None:
            self.book.put(p+".opener-retired-boundary",prior)
        else:
            a.need(existing==prior,"test-authority-old-opener-exit-drift")
        raw,sig=self._tickets(b,(("rotation-intent.json",16384),("rotation-intent.sig",128)))
        rotation.arm_and_start_once(self.book,self,b,raw,sig)

    def observe_test_broker_start_boundary(self,b):
        return self.late.boundary_before_listen(b)

    def observe_running_registered_test_opener(self,b):
        p="attempt."+b["attempt"]
        recorded=self.book.get(p+".opener-rotation.pre-restart")
        live=self.observe_exact_registered_opener_unit(b)
        a.need(live["active"] is True and live["invocation"]==recorded["invocation"] and
               live["pid"]==recorded["pid"] and native_fd.incarnation(live["pid"])==recorded["procBirth"],
               "test-authority-opener-no-longer-the-rotated-session")
        return {"pid":live["pid"],"invocation":live["invocation"],"attempt":b["attempt"],"session":b["session"]}

    def observe_owned_handoff_ready_to_close(self,b,lease):
        return self.observe_locked_test_binding()==b and lease.matches_native_handoff() is True and \
               self.book.get("attempt."+b["attempt"]+".step.deliver.confirmed") is not None

    def observe_owned_handoff_exit(self,b,pin):
        self.observe_locked_test_binding()
        p="attempt."+b["attempt"]+".step.start"
        mark=self.book.get(p+".broker-listening")
        valid=(mark is not None and mark["filesystem"]==pin and broker_fence.descriptor_view_clear(mark["kernelInode"],pin))
        if valid and self.book.get(p+".broker-closed-observed") is None:
            self.book.put(p+".broker-closed-observed",mark)
        return valid

    def observe_exact_broker_binding(self,b,first_open):
        a.need(first_open is False,"test-authority-recovery-not-first-open")
        return self.observe_locked_test_binding()

    def observe_reviewed_root_directory(self,b):
        self.observe_locked_test_binding()
        fd=os.open(layout.ROOT,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
        try:
            layout.validate_directory(fd)
            return True
        finally:
            os.close(fd)

    def observe_voluntary_broker_exit(self,b,mark):
        self.observe_locked_test_binding()
        p="attempt."+b["attempt"]+".step.start"
        return self.book.get(p+".broker-closed-observed")==mark and \
               broker_fence.descriptor_view_clear(mark["kernelInode"],mark["filesystem"])

    def retire_owned_handoff_via_protected_service(self,b,pin):
        a.need(self.observe_owned_handoff_exit(b,pin),"test-authority-broker-exit-unproved")
        return self.late.retire_broker(b)

    def observe_owned_handoff_path_retired(self,b,pin):
        return self.observe_protected_broker_exit_complete(b) and \
               self.book.get("attempt."+b["attempt"]+".step.start.isolated-retire-confirmed")["filesystem"]==pin

    def observe_protected_broker_exit_complete(self,b):
        self.observe_locked_test_binding()
        p="attempt."+b["attempt"]+".step.start"
        confirm=self.book.get(p+".isolated-retire-confirmed")
        consumed=self.book.get(p+".isolated-retire-reserved")
        return (isinstance(confirm,dict) and isinstance(consumed,dict) and
                confirm["filesystem"]==consumed["filesystem"] and confirm["replacementPathAbsent"] is True and
                not os.path.lexists(layout.HANDOFF))

    def prepare_renewal_witness(self,attempt):
        choice=renewal.current_selection(self.base)
        a.need(choice["attempt"]==attempt,"test-authority-renewal-selection-divergent")
        _,_,pending=renewal.paths(self.base,choice)
        if os.path.lexists(pending):
            raw=a.private(pending,16384)
            a.need(a.obj(raw)["record"]["attempt"]==attempt,"test-authority-foreign-pending-renewal")
            return {"status":"test-runtime-renewal-pending-signature","sha256":a.sha(raw)}
        return self.bridge.renewal.prepare(attempt)

    def seal_recovery_proof(self,attempt):
        return self.proof_sealer.seal(attempt)

    def observe_authoritative_clean_recovery(self,b,receipts):
        return self.proof_sealer.observe(b,receipts)
