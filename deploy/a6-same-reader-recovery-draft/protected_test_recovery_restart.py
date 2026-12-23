"""Native same-object restart and descriptor lease under an exact booked attempt."""
import os

import environment_acceptance as a
import protected_test_broker_exit as exit_op
import protected_test_broker_layout as layout
import protected_test_opener_endpoint_pins as pins
import protected_test_pre_restart_opener as attest
import protected_test_recovery_opener_hook as rotation
import protected_test_renewal_dispatch_bridge as transfer
import protected_test_same_node_actuation as engine
import protected_test_socket_retirement as endpoints
import same_node_dispatcher as dispatch
import same_node_runtime_binding as runtime


class RestartAndDelivery:
    def __init__(self,book,authority,bridge,transport_class,broker_class,delivery_class,attempt):
        self.book,self.authority,self.bridge=book,authority,bridge
        self.transport=transport_class(book,broker_class(book,authority),
                                      delivery_class(book,transfer.TransferOnlyObserver(bridge,attempt)))

    def _prestart(self,b):
        h=self.authority
        a.need(self.book.locked and h.observe_locked_test_binding()==b and
               h.observe_no_legacy_lane() is True,"test-restart-registered-binding-required")
        prefix="attempt."+b["attempt"]
        previous=attest.checked_retirements(self.book,prefix,b)
        expected=self.book.get(prefix+".opener-rotation.pre-restart")
        drained=self.book.get(prefix+".step.drain.observed-exit")
        a.need(isinstance(expected,dict) and expected["bindingSha256"]==a.sha(a.enc(b)) and
               expected["retirements"]==previous and expected["nodeStarted"] is False and
               expected["baselineProved"] is False and isinstance(drained,dict) and
               self.book.get(prefix+".step.drain.confirmed") is not None,
               "test-restart-drain-retirement-or-opener-unproved")
        row=h.observe_exact_test_node(b)
        engine.validate_dispatch_state("start",row)
        a.need(row["State"]["FinishedAt"]==drained["finishedAt"] and
               row["State"]["StartedAt"]==drained["oldStart"] and
               not endpoints.live_docker_dependents(),
               "test-restart-exact-object-or-dependent-divergent")
        current=runtime.shown_unit()
        pid=expected["pid"]
        live_pins=pins.collect_once(pid)
        a.need(current["ActiveState"]=="active" and
               (current["MainPID"],current["InvocationID"])==(str(pid),expected["invocation"]) and
               runtime.proc_group(pid)==current["ControlGroup"] and
               live_pins==expected["endpoints"] and rotation.SELECTION.exists(),
               "test-restart-rotated-opener-incarnation-divergent")
        return {"attempt":b["attempt"],"safe":True,"session":b["session"],
                "stoppedSha256":a.sha(a.enc(row["State"])),"openerSha256":a.sha(a.enc(expected))}

    def precondition(self,step,b):
        if step=="start":
            return self._prestart(b)
        a.need(step=="deliver","test-restart-not-delivery")
        active=self.transport.native.binding(b)
        a.need(self.transport.binding==b and self.transport.lease is not None and
               self.transport.lease.matches_native_handoff(),
               "test-restart-listener-not-original")
        return {"attempt":b["attempt"],"safe":True,"session":b["session"],
                "nativeSceneSha256":a.sha(a.enc(active))}

    def dispatch(self,step,reserve,witness):
        b=reserve["runtime"]
        self.authority.verify_unit()
        a.need(reserve["preconditionSha256"]==a.sha(a.enc(witness)) and
               self.precondition(step,b)==witness,"test-restart-dispatch-fence-lost")
        engine.SealedBooking(self.book).consume_dispatch_slot_once(step,reserve)
        if step=="start":
            self.transport.before_one_start(reserve)
            a.need(self._prestart(b)==witness and self.transport.lease.matches_native_handoff(),
                   "test-restart-start-before-listener-refused")
            engine.emit_engine_request("start",b["objectId"])
        else:
            self.transport.deliver(reserve,witness)

    def result(self,step,reserve):
        b=reserve["runtime"]
        if step=="deliver":
            return self.transport.observe_delivery(reserve)
        a.need(step=="start","test-restart-result-step")
        drained=self.book.get("attempt."+b["attempt"]+".step.drain.observed-exit")
        observed=self.bridge.observe_bootstrap(b["attempt"],drained)
        if observed is None:
            return None
        return {"attempt":b["attempt"],"step":"start","session":b["session"],
                "evidenceSha256":a.sha(a.enc(observed))}

    def boundary_before_listen(self,b):
        self._prestart(b)
        fd=os.open(layout.ROOT,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
        try:
            directory=endpoints.pinned_stat(layout.validate_directory(fd))
        finally:
            os.close(fd)
        return {"attempt":b["attempt"],"session":b["session"],"boot":b["boot"],"directory":directory,
                "sameObjectStopped":True,"bothRetirementsConfirmed":True,"noDependents":True}

    def retire_broker(self,b):
        return exit_op.retire_isolated_endpoint(self.book,self.authority,b,first_open=False)
