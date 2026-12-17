"""Observe a rotated test opener before any Engine start; not a WA witness."""
import os

import environment_acceptance as a
import protected_test_installed_activation as activation
import origin_readback_adapter as roles
import same_node_native_delivery as native
import same_node_runtime_binding as runtime
import protected_test_opener_endpoint_pins as pins
import protected_test_recovery_opener_hook as rotation
import protected_test_recovery_opener_rotation as intent_contract


def checked_retirements(book,prefix,binding):
    result={}
    for step in ("retire-reader","retire-claim"):
        base=prefix+".step."+step
        reserve=book.get(base+".reserved")
        receipt=book.get(base+".confirmed")
        a.need(isinstance(reserve,dict) and reserve.keys()=={"attempt","step","runtime","preconditionSha256"} and
               reserve["attempt"]==binding["attempt"] and reserve["step"]==step and reserve["runtime"]==binding and
               a.HEX.fullmatch(reserve["preconditionSha256"]) and isinstance(receipt,dict) and
               receipt.keys()=={"attempt","step","session","evidenceSha256"} and
               (receipt["attempt"],receipt["step"],receipt["session"])==(binding["attempt"],step,binding["session"]) and
               a.HEX.fullmatch(receipt["evidenceSha256"]),"test-prestart-opener-retirement-unconfirmed")
        result[step]={"receiptSha256":a.sha(a.enc(receipt)),"evidenceSha256":receipt["evidenceSha256"]}
    a.need(result["retire-reader"]["evidenceSha256"]!=result["retire-claim"]["evidenceSha256"],
           "test-prestart-opener-retirement-evidence-aliased")
    return result


def attest(dispatcher,authority,attempt):
    book=dispatcher.b
    a.need(os.geteuid()==0 and book.locked and a.HEX.fullmatch(attempt),"test-prestart-opener-lock-or-attempt")
    prefix,registered=dispatcher.load(attempt)
    b=dispatcher.scene(registered)
    a.need(b["environment"]=="test" and b["attempt"]==attempt,"test-prestart-opener-foreign-binding")

    def sample():
        snap=activation.snapshot_for_binding("recovery",b)
        a.need(dispatcher.scene(registered)==b and authority.observe_locked_test_binding()==b and
               authority.observe_no_legacy_lane() is True and runtime.boot_id()==b["boot"] and
               snap["role"]["journalSha256"]==b["journalSha256"] and
               book.get(prefix+".step.start.reserved") is None,
               "test-prestart-opener-binding-or-start-divergent")
        retired=checked_retirements(book,prefix,b)
        raw=a.private(rotation.INTENT,16384)
        sig=a.private(rotation.SIGNATURE,128)
        intent=a.obj(raw)
        prior=intent["prior"]
        mark=book.get(prefix+".opener-rotation.start-reserved")
        a.need(raw==a.enc(intent_contract.claim(b,prior,intent["nextSession"],intent["issuedAt"],intent["expiresAt"])) and
               authority.verify_lab_enrollment_authority(intent_contract.DOMAIN+raw,sig) is True and
               mark=={"rotationIntentSha256":a.sha(raw),"previousSession":prior["session"],
                      "nextSession":b["session"],"priorExitSha256":prior["exitSha256"],
                      "priorBirthSha256":prior["birthSha256"],"observeOnlyAfter":True} and
               book.get("opener-session."+b["session"])=={"attempt":attempt,"rotationIntentSha256":a.sha(raw)},
               "test-prestart-opener-intent-unconfirmed")
        cfg=authority.observe_registered_test_opener_contract(b)
        a.need(all(cfg[k]==v for k,v in {"environmentId":b["environmentId"],"generation":b["generation"],
               "journalSha256":b["journalSha256"],"node":b["objectId"],"unitSha256":prior["unitSha256"],
               "session":prior["session"]}.items()),"test-prestart-opener-unit-unregistered")
        live=authority.observe_exact_registered_opener_unit(b)
        inv,pid=live["invocation"],live["pid"]
        a.need(live["active"] is True and live["unitSha256"]==cfg["unitSha256"] and
               runtime.INV.fullmatch(inv) and inv!=prior["invocation"] and type(pid) is int and pid>1 and
               runtime.proc_credentials(pid)==(pid,1000,1000),
               "test-prestart-opener-new-incarnation-unproved")
        expected={"kind":"TEST_RECOVERY_OPENER_BIRTH_V1","rotationIntentSha256":mark["rotationIntentSha256"],
           "attempt":attempt,"generation":b["generation"],"journalSha256":b["journalSha256"],
           "node":b["objectId"],"session":b["session"],"invocation":inv,"boot":b["boot"]}
        base=a.ROOT/"genesis"
        marker=base/("recovery-opener-birth-"+attempt+"-"+b["session"]+".json")
        a.need(a.private(marker)==a.enc(expected) and authority.observe_mixed_opener_markers(b) is False,
               "test-prestart-opener-marker-divergent")
        node=authority.observe_exact_test_node(b)
        state=node["State"]
        a.need(node["Id"]==b["objectId"] and node["Image"]=="sha256:"+b["imageDigest"] and
               activation.normalized_digest(node,snap["bridgeId"])==b["definitionSha256"] and state["Running"] is False and
               state["Pid"]==0 and state["Status"]=="exited","test-prestart-opener-node-not-stopped")
        return {"kind":"TEST_ROTATED_OPENER_PRE_RESTART_V1","environment":"test",
                "bindingSha256":a.sha(a.enc(b)),"attempt":attempt,"generation":b["generation"],"boot":b["boot"],
                "journalSha256":b["journalSha256"],"objectId":b["objectId"],"session":b["session"],
                "pid":pid,"invocation":inv,"procBirth":native.incarnation(pid),
                "unitSha256":cfg["unitSha256"],"birthSha256":a.sha(a.enc(expected)),
                "endpoints":pins.collect_once(pid),"retirements":retired,
                "nodeStarted":False,"descriptorDelivered":False,"waReadyProved":False,"baselineProved":False}
    observed=sample()
    a.need(sample()==observed,"test-prestart-opener-live-observation-drift")
    name=prefix+".opener-rotation.pre-restart"
    old=book.get(name)
    if old is None:
        book.put(name,observed)
    else:
        a.need(old==observed,"test-prestart-opener-existing-witness-divergent")
    return observed
