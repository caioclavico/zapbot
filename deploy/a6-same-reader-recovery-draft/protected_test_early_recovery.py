"""Protected early recovery adapter. No generic CLI or production route."""
import os

import environment_acceptance as a
import origin_readback_adapter as roles
import protected_test_opener_endpoint_pins as pin
import protected_test_prior_opener_stop as stop
import protected_test_retirement_readback as observed
import protected_test_same_node_actuation as engine
import protected_test_socket_retirement as sockets
import same_node_dispatcher as dispatch
import same_node_lifecycle_observer as life
import same_node_runtime_binding as native


class _RetirementScope(observed.RetirementObserver):
    def __init__(self,book,older):
        super().__init__(book)
        self.older=older

    def opener_exit(self,binding,former):
        old=binding|{"session":self.older["session"],"attempt":self.older["attempt"]}
        return super().opener_exit(old,former)


class EarlyRecovery:
    def __init__(self,book,authority,bridge,*,unit_sha=None):
        self.book,self.host,self.bridge=book,authority,bridge
        self.unit_sha=unit_sha if unit_sha is not None else authority.unit_sha
        self._binding=None

    def scene(self,b):
        a.need(os.geteuid()==0 and self.book.locked and b["environment"]=="test" and
               self.host.observe_exact_registration(b["attempt"])==b and
               self.host.observe_no_legacy_lane() is True and native.boot_id()==b["boot"],
               "test-early-recovery-scene-divergent")
        return "attempt."+b["attempt"]

    def observe_locked_test_binding(self):
        a.need(self.book.locked and self._binding is not None,"test-early-recovery-context-absent")
        self.scene(self._binding)
        return self._binding

    def observe_test_binding(self):
        return self.observe_locked_test_binding()

    def observe_no_legacy_lane(self):
        return self.host.observe_no_legacy_lane()

    def verify_lab_enrollment_authority(self,raw,sig):
        return self.host.verify_lab_enrollment_authority(raw,sig)

    def observe_running_prior_test_opener(self,b):
        p=self.scene(b)
        old=self.book.get(p+".older-runtime")
        a.need(isinstance(old,dict) and old["session"]!=b["session"],"test-early-prior-opener-missing")
        live=native.shown_unit()
        a.need(live["ActiveState"]=="active" and live["InvocationID"]==old["invocation"] and
               live["MainPID"]==str(old["pid"]) and native.proc_group(old["pid"])==live["ControlGroup"],
               "test-early-prior-opener-drift")
        return {k:old[k] for k in ("pid","invocation","boot","session","unitSha256","birthSha256")}

    def capture_before_drain(self,b,old):
        p=self.scene(b)
        a.need(self.book.get(p+".step.drain.reserved") is None,
               "test-early-already-drain-reserved")
        r=old.record
        a.need(r["attempt"]!=b["attempt"] and r["scopeSession"]!=b["session"] and
               (r["originJournalSha256"],r["definitionSha256"],r["objectId"],r["boot"])==
               (b["journalSha256"],b["definitionSha256"],b["objectId"],b["boot"]),
               "test-early-original-runtime-divergent")
        self.bridge.capture_before_drain(b["attempt"],old)
        previous=b|{"attempt":r["attempt"],"session":r["scopeSession"]}
        scene=old.opener_state()
        birth=a.private(stop.BASE/("opener-birth-"+r["scopeSession"]+".json"))
        original={"attempt":r["attempt"],"pid":r["openerPid"],"invocation":scene["InvocationID"],
                  "boot":b["boot"],"session":r["scopeSession"],"unitSha256":r["openerUnitSha256"],
                  "birthSha256":a.sha(birth)}
        ends=pin.collect_once(r["openerPid"])
        w=life.NativeLifecycleObserver(old).before_drain(previous)|{"attempt":b["attempt"]}
        a.need(old.opener_state()==scene and pin.collect_once(r["openerPid"])==ends and
               self.scene(b)==p,"test-early-pre-drain-observation-drift")
        for name,value in (("older-runtime",original),("socket-pins-before-drain",ends),("drain-witness",w)):
            oldval=self.book.get(p+"."+name)
            if oldval is None:
                self.book.put(p+"."+name,value)
            else:
                a.need(oldval==value,"test-early-pre-drain-record-divergent")
        return w

    def precondition(self,step,b):
        p=self.scene(b)
        w=self.book.get(p+".drain-witness")
        a.need(isinstance(w,dict) and w["attempt"]==b["attempt"] and w["safe"] is True and
               isinstance(self.book.get(p+".pre-drain"),dict),"test-early-pre-drain-required")
        if step=="drain":
            return w
        a.need(step in sockets.ALLOWED and self.observe_same_node_voluntary_exit(b) is True and
               self.observe_registered_opener_exit(b) is True,
               "test-early-retire-before-authorized-exit")
        pins=self.book.get(p+".socket-pins-before-drain")
        sockets.validate_pins(pins)
        return pins|{"attempt":b["attempt"],"session":b["session"],"safe":True}

    def _observer(self,b):
        p=self.scene(b)
        old=self.book.get(p+".older-runtime")
        a.need(isinstance(old,dict),"test-early-original-opener-not-recorded")
        return _RetirementScope(self.book,old),{k:old[k] for k in ("pid","invocation","session","attempt")}

    def observe_registered_opener_exit(self,b):
        p=self.scene(b)
        ob,former=self._observer(b)
        term=self.book.get(p+".prior-opener.term-reserved")
        a.need(type(term) is dict and term["observeOnlyAfter"] is True and
               a.HEX.fullmatch(term["intentSha256"]) and term["endpoints"]==self.book.get(p+".socket-pins-before-drain") and
               all(term["prior"][k]==former[k] for k in ("pid","invocation","session")),
               "test-early-opener-term-reservation-divergent")
        return bool(ob.opener_exit(b,former))

    def observe_ended_test_opener(self,b):
        p=self.scene(b)
        old=self.book.get(p+".older-runtime")
        a.need(self.observe_registered_opener_exit(b),"test-early-opener-not-ended")
        ended=a.private(stop.BASE/("opener-exit-"+old["session"]+".json"))
        return {k:old[k] for k in ("boot","unitSha256","invocation","session","birthSha256")} | {
            "exitSha256":a.sha(ended)}

    def _drained(self,b):
        p=self.scene(b)
        row=native.docker_state(b["objectId"])
        roles.require_durable_maintenance(row)
        a.need(roles.definition_digest(row)==b["definitionSha256"],"test-early-drain-definition-divergent")
        w=self.book.get(p+".drain-witness")
        app=life.maintenance()
        fact=life.voluntary_exit(b,w,row,app)
        if fact is None:
            return None
        again=native.docker_state(b["objectId"])
        a.need(life.voluntary_exit(b,w,again,life.maintenance())==fact and
               roles.definition_digest(again)==b["definitionSha256"],"test-early-drain-fact-drift")
        return fact

    def observe_same_node_voluntary_exit(self,b):
        p=self.scene(b)
        recorded=self.book.get(p+".step.drain.observed-exit")
        live=self._drained(b)
        return live is not None and live==recorded and self.book.get(p+".step.drain.confirmed")=={
            "attempt":b["attempt"],"step":"drain","session":b["session"],"evidenceSha256":a.sha(a.enc(live))}

    def close_old_opener_if_needed(self,b,inputs=None):
        p=self.scene(b)
        engine.service_observation(self.unit_sha)
        a.need(self.observe_same_node_voluntary_exit(b),"test-early-opener-stop-before-drain")
        self._binding=b
        try:
            sent=self.book.get(p+".prior-opener.term-reserved")
            if sent is not None:
                # No replay following uncertain dispatch. Missing marker stays pending.
                try:
                    self.observe_registered_opener_exit(b)
                except FileNotFoundError:
                    raise dispatch.Pending("test-early-prior-opener-exit-unobserved") from None
                return "test-prior-opener-observed-exited"
            if inputs is None:
                inputs=self.host.read_signed_prior_opener_stop(b)
            pins=self.book.get(p+".socket-pins-before-drain")
            prior=self.observe_running_prior_test_opener(b)
            a.need(stop.observe_quiet(prior["pid"],prior["invocation"])==pins,
                   "test-early-post-drain-pins-divergent")
            return stop.stop_once(self.book,self,b,*inputs)
        finally:
            self._binding=None

    def observes_held_retirement_slot(self,reserve):
        p=self.scene(reserve["runtime"])+".step."+reserve["step"]
        return self.book.get(p+".reserved")==reserve and self.book.get(p+".dispatch-consumed")=={
            "reservationSha256":a.sha(a.enc(reserve)),"observeOnlyAfter":True}

    def observe_exact_first_retirement(self,b):
        p=self.scene(b)+".step.retire-reader"
        stored=self.book.get(p+".observed-directory")
        a.need(isinstance(stored,dict) and stored["receipt"]==self.book.get(p+".confirmed"),
               "test-early-first-retirement-unconfirmed")
        return stored["directory"]

    def observe_no_live_dependents_or_descriptors(self,b):
        p=self.scene(b)
        _,kernel,filesystem=sockets.validate_pins(self.book.get(p+".socket-pins-before-drain"))
        return not sockets.live_docker_dependents() and sockets.observe_no_descriptor_holder(kernel,filesystem)

    def observe_retired_both_original_endpoints(self,b):
        p=self.scene(b)
        for s in sockets.ALLOWED:
            q=p+".step."+s
            stored=self.book.get(q+".observed-directory")
            if not isinstance(stored,dict) or stored["receipt"]!=self.book.get(q+".confirmed"):
                return False
        return True

    def retire_one_bound_endpoint_via_registered_service(self,step,reserve,witness):
        b=reserve["runtime"]
        self.scene(b)
        self._binding=b
        try:
            sockets.retired_endpoint(step,reserve,witness,self)
        finally:
            self._binding=None

    def dispatch(self,step,reserve,witness):
        b=reserve["runtime"]
        p=self.scene(b)
        q=p+".step."+step
        engine.service_observation(self.unit_sha)
        book=engine.SealedBooking(self.book)
        a.need(step in {"drain",*sockets.ALLOWED} and self.precondition(step,b)==witness and
               reserve["preconditionSha256"]==a.sha(a.enc(witness)) and
               self.book.get(q+".reserved")==reserve and book.consume_dispatch_slot_once(step,reserve),
               "test-early-once-dispatch-divergent")
        if step=="drain":
            row=native.docker_state(b["objectId"])
            roles.require_durable_maintenance(row)
            engine.validate_dispatch_state(step,row)
            s=row["State"]
            a.need(row["Id"]==b["objectId"] and row["Image"]=="sha256:"+b["imageDigest"] and
                   roles.definition_digest(row)==b["definitionSha256"] and
                   (s["StartedAt"],s["Pid"],life.fd.incarnation(s["Pid"]),native.proc_group(s["Pid"]))==
                     (witness["start"],witness["pid"],witness["procBirth"],witness["cgroup"]) and
                   self.scene(b)==p and self.book.get(q+".reserved")==reserve and
                   self.observe_running_prior_test_opener(b)["unitSha256"]==
                     self.book.get(p+".older-runtime")["unitSha256"],
                   "test-early-docker-drain-incarnation-changed")
            engine.emit_engine_request(step,b["objectId"])
        else:
            self.retire_one_bound_endpoint_via_registered_service(step,reserve,witness)

    def result(self,step,reserve):
        b=reserve["runtime"]
        p=self.scene(b)+".step."+step
        a.need(step in {"drain",*sockets.ALLOWED} and self.book.get(p+".reserved")==reserve and
               self.book.get(p+".dispatch-consumed")=={"reservationSha256":a.sha(a.enc(reserve)),"observeOnlyAfter":True},
               "test-early-result-reservation-divergent")
        if step=="drain":
            fact=self._drained(b)
            if fact is None:
                return None
            key=p+".observed-exit"
            receipt={"attempt":b["attempt"],"step":step,"session":b["session"],
                     "evidenceSha256":a.sha(a.enc(fact))}
        else:
            observer,former=self._observer(b)
            first=self.observe_exact_first_retirement(b) if step=="retire-claim" else None
            result=observer.retirement(step,reserve,self.precondition(step,b),former,first_directory=first)
            if result is None:
                return None
            receipt,directory=result
            key=p+".observed-directory"
            fact={"directory":directory,"receipt":receipt}
        seen=self.book.get(key)
        if seen is None:
            self.book.put(key,fact)
        else:
            a.need(seen==fact,"test-early-result-proof-drift")
        return receipt
