"""Connect the test dispatcher book to before/after read-only observations."""
import os

import environment_acceptance as a
import protected_test_runtime_renewal as renewed
import protected_test_successor_measurement as successor
import same_node_dispatcher as control
import same_node_lifecycle_observer as lifecycle
import same_node_native_delivery as native
import same_node_runtime_binding as runtime
import same_node_whatsapp_session as wa


class RenewalBridge:
    def __init__(self,dispatcher,base,issuer):
        self.dispatcher,self.book=dispatcher,dispatcher.b
        self.base,self.issuer=base,issuer
        self.renewal=renewed.RuntimeRenewal(self.book,base,issuer,self._measure_for_issuer)

    def _scene(self,attempt):
        a.need(os.geteuid()==0 and self.book.locked and control.matches(control.HEX,attempt),
               "test-renewal-bridge-book-required")
        prefix,registered=self.dispatcher.load(attempt)
        binding=self.dispatcher.scene(registered)
        a.need(binding["environment"]=="test" and binding["attempt"]==attempt,
               "test-renewal-bridge-attempt-divergent")
        return prefix,binding

    def capture_before_drain(self,attempt,observer):
        prefix,b=self._scene(attempt)
        a.need(self.book.get(prefix+".step.drain.reserved") is None and
               not os.path.lexists(self.base/renewed.rotation.SELECTION.name),
               "test-renewal-bridge-before-drain-expired")
        original_raw,original=renewed.signed_original(self.base,self.issuer)
        observer.verify_binding()
        a.need(observer.record==original and observer.record_raw==original_raw and
               all(original[k]==b[k] for k in ("environmentId","generation","objectId","boot","imageDigest",
                                             "definitionSha256","scopeCount","scopeSha256","waSessionSha256"))
               and original["originJournalSha256"]==b["journalSha256"] and original["attempt"]!=attempt and
               original["scopeSession"]!=b["session"],"test-renewal-bridge-original-scene-divergent")
        prior=self.book.get(prefix+".pre-drain-wa-witness")
        mark=self.book.get(prefix+".pre-drain")
        if prior is None and mark is None:
            prior=observer.authenticated_wa_session(original["attempt"])
        a.need(wa._valid(prior) and prior["attempt"]==original["attempt"] and
               prior["scopeSession"]==original["scopeSession"] and
               prior["account"]["sessionSha256"]==original["waSessionSha256"] and
               self._scene(attempt)==(prefix,b),"test-renewal-bridge-original-witness-divergent")
        expected={"attempt":attempt,"priorAttempt":original["attempt"],
                  "originalSha256":a.sha(original_raw),"waWitnessSha256":a.sha(a.enc(prior))}
        if mark is None:
            a.need(self.book.get(prefix+".pre-drain-wa-witness") is None,
                   "test-renewal-bridge-interrupted-witness-commit")
            self.book.put(prefix+".pre-drain-wa-witness",prior)
            self.book.put(prefix+".pre-drain",expected)
        else:
            a.need(mark==expected,"test-renewal-bridge-original-ledger-divergent")
        observer.verify_binding()
        return expected

    def observe_bootstrap(self,attempt,drained):
        prefix,b=self._scene(attempt)
        reserve=self.book.get(prefix+".step.start.reserved")
        opener=self.book.get(prefix+".opener-rotation.pre-restart")
        a.need(isinstance(reserve,dict) and reserve["runtime"]==b and reserve["step"]=="start" and
               isinstance(opener,dict) and opener["bindingSha256"]==a.sha(a.enc(b)) and
               opener["nodeStarted"] is opener["baselineProved"] is opener["descriptorDelivered"] is False and
               self.book.get(prefix+".step.drain.confirmed") is not None and
               self.book.get(prefix+".step.drain.observed-exit")==drained,
               "test-renewal-bridge-unreserved-bootstrap")
        def sample():
            row=runtime.docker_state(b["objectId"])
            a.need(runtime.readback.definition_digest(row)==b["definitionSha256"],
                   "test-renewal-bridge-start-definition-divergent")
            fact=lifecycle.same_object_restart(b,drained,row,lifecycle.maintenance())
            if fact is None:
                return None
            pid=fact["pid"]
            a.need(os.readlink(f"/proc/{pid}/exe")==native.BOOTSTRAP and
                   runtime.proc_credentials(pid)==(pid,1000,1000),
                   "test-renewal-bridge-native-bootstrap-divergent")
            return fact|{"procBirth":native.incarnation(pid),"cgroup":runtime.proc_group(pid)}
        live=sample()
        if live is None:
            return None
        name=prefix+".step.start.observed-bootstrap"
        existing=self.book.get(name)
        a.need(sample()==live and self._scene(attempt)==(prefix,b) and
               self.book.get(prefix+".step.start.reserved")==reserve,
               "test-renewal-bridge-bootstrap-drift")
        if existing is None:
            self.book.put(name,live)
        else:
            a.need(existing==live,"test-renewal-bridge-bootstrap-already-different")
        return live

    def measure_after_native_send(self,attempt):
        prefix,b=self._scene(attempt)
        saved=self.book.get(prefix+".pre-drain-wa-witness")
        restarted=self.book.get(prefix+".step.start.observed-bootstrap")
        a.need(saved is not None and restarted is not None,
               "test-renewal-bridge-real-before-or-after-witness-missing")
        return successor.SuccessorMeasurement(self.book).collect(b,restarted,saved)

    def _measure_for_issuer(self,book,selection,original,original_sha):
        prefix,b=self._scene(selection["attempt"])
        d=self.book.get(prefix+".step.deliver.confirmed")
        prior=self.book.get(prefix+".pre-drain")
        a.need(book is self.book and selection["session"]==b["session"] and
               d is not None and (d["step"],d["session"],d["attempt"])==
               ("deliver",b["session"],b["attempt"]) and a.HEX.fullmatch(d["evidenceSha256"]) and
               prior is not None and prior["originalSha256"]==original_sha and
               prior["priorAttempt"]==original["attempt"],
               "test-renewal-bridge-delivery-or-baseline-not-confirmed")
        return self.measure_after_native_send(b["attempt"])


class TransferOnlyObserver:
    """Expose bootstrapped native peer identity, never an accepted baseline.

    The delivery command needs the new PID before it can pass FD3. Once
    delivered, native HMAC observations can independently certify acceptance.
    """
    def __init__(self,bridge,attempt):
        self.bridge,self.attempt=bridge,attempt

    def verify_binding(self):
        prefix,b=self.bridge._scene(self.attempt)
        old=self.bridge.book.get(prefix+".pre-drain")
        opener=self.bridge.book.get(prefix+".opener-rotation.pre-restart")
        started=self.bridge.book.get(prefix+".step.start.observed-bootstrap")
        a.need(isinstance(old,dict) and isinstance(opener,dict) and isinstance(started,dict) and
               opener["bindingSha256"]==a.sha(a.enc(b)) and opener["baselineProved"] is False and
               opener["waReadyProved"] is False and
               (started["attempt"],started["objectId"])==(self.attempt,b["objectId"]) and
               self.bridge.book.get(prefix+".step.start.confirmed") is not None,
               "test-transfer-bootstrap-witness-unavailable")
        raw,original=renewed.signed_original(self.bridge.base,self.bridge.issuer)
        choice=renewed.current_selection(self.bridge.base)
        a.need(old["originalSha256"]==a.sha(raw) and
              (choice["attempt"],choice["session"])==(self.attempt,b["session"]) and
              all(original[k]==b[k] for k in ("scopeCount","scopeSha256","waSessionSha256",
                                              "objectId","definitionSha256","boot")) and
              runtime.boot_id()==b["boot"],"test-transfer-binding-drift")
        return b,opener,started

    @property
    def record(self):
        b,opener,started=self.verify_binding()
        return b|{"scopeSession":b["session"],"originJournalSha256":b["journalSha256"],
                  "receiverPid":started["pid"],"nodeStart":started["startedAt"],"openerPid":opener["pid"]}

    def node(self):
        b,opener,started=self.verify_binding()
        row=runtime.docker_state(b["objectId"])
        state=row["State"]
        a.need(row["Id"]==b["objectId"] and row["Image"]=="sha256:"+b["imageDigest"] and
               runtime.readback.definition_digest(row)==b["definitionSha256"] and
               state["Running"] is True and (state["Pid"],state["StartedAt"])==
               (started["pid"],started["startedAt"]) and
               native.incarnation(started["pid"])==started["procBirth"] and
               runtime.proc_group(started["pid"])==started["cgroup"],
               "test-transfer-new-node-incarnation-divergent")
        return row

    def opener_state(self):
        b,opener,_=self.verify_binding()
        state=runtime.shown_unit()
        a.need(state["ActiveState"]=="active" and
               (state["InvocationID"],state["MainPID"])==(opener["invocation"],str(opener["pid"])) and
               native.incarnation(opener["pid"])==opener["procBirth"] and
               runtime.proc_group(opener["pid"])==state["ControlGroup"],
               "test-transfer-new-opener-incarnation-divergent")
        return state

    def authenticated_scope_twice(self,attempt):
        a.need(attempt==self.attempt,"test-transfer-foreign-read-attempt")
        measured=self.bridge.measure_after_native_send(attempt)
        r=measured["record"]
        return [{"readId":rid,"authenticated":True,"pairingRequired":False,
                 "session":r["scopeSession"],"count":r["scopeCount"],
                 "scopeSha256":r["scopeSha256"],"waSessionSha256":r["waSessionSha256"]}
                for rid in measured["readIds"]]
