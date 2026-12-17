"""Separate test recovery hook branch; does not consume initial marker names as new markers."""
import os
from pathlib import Path
import time
import subprocess

import environment_acceptance as a
import protected_test_recovery_opener_rotation as rotate
import protected_test_opener_reservation as lock
import protected_test_supervisor as supervisor
import protected_test_socket_retirement as sockets
import same_node_dispatcher as dispatcher

BASE=a.ROOT/"genesis"
BOOK=BASE/"same-node-dispatch"
SELECTION=BASE/"recovery-opener-selection.json"
INTENT=BASE/"recovery-opener-intent.json"
SIGNATURE=BASE/"recovery-opener-intent.sig"


def marker_name(verb,attempt,session):
    a.need(verb in {"birth","exit"} and all(isinstance(x,str) and a.HEX.fullmatch(x)
           for x in (attempt,session)),"test-recovery-opener-marker-syntax")
    return BASE/("recovery-opener-"+verb+"-"+attempt+"-"+session+".json")


def registered(binding,read):
    prefix="attempt."+binding["attempt"]
    r=read(prefix+".registration")
    marker=read(prefix+".registered")
    a.need(dispatcher.identity(dispatcher.signed_registration(a.enc(r["registration"])))==binding and
           marker=={"registrationSha256":a.sha(a.enc(r))} and
           a.HEX.fullmatch(r["authorizationSha256"]) and
           read("nonce."+r["registration"]["nonce"])=={
                 "attempt":binding["attempt"],"registrationSha256":a.sha(a.enc(r["registration"]))} and
           read(prefix+".concluded",optional=True) is None,
           "test-recovery-opener-not-registered")
    for step in ("drain","retire-reader","retire-claim"):
        done=read(prefix+".step."+step+".confirmed")
        a.need(set(done)=={"attempt","step","session","evidenceSha256"} and
               (done["attempt"],done["step"],done["session"])==(binding["attempt"],step,binding["session"]) and
               a.HEX.fullmatch(done["evidenceSha256"]),"test-recovery-opener-unconfirmed-prior-stage")
    return prefix


def arm_and_start_once(book,authority,binding,raw,signature):
    """Selected only by the protected recovery coordinator, not a CLI."""
    a.need(book.locked and os.geteuid()==0,"test-recovery-opener-arm-not-protected")
    prefix="attempt."+binding["attempt"]+".opener-rotation"
    if book.get(prefix+".start-reserved") is not None:
        raise dispatcher.Pending("test-recovery-opener-start-reserved-observe-only")
    prior=rotate.check_observed_intent(book,authority,binding,raw,signature)["prior"]
    def read(name,optional=False):
        data=book.get(name)
        a.need(data is not None or optional,"test-recovery-opener-book-fact-missing")
        return data
    def safe_before_start():
        registered(binding,read)
        a.need(authority.observe_locked_test_binding()==binding and
               authority.observe_ended_test_opener(binding)==prior and
               authority.observe_both_exact_retirements(binding) is True and
               authority.observe_mixed_opener_markers(binding) is False and
               authority.observe_test_opener_inactive(binding) is True and
               not sockets.live_docker_dependents() and not any(os.path.lexists(sockets.SCOPE/n)
               for n in sockets.ALLOWED.values()),"test-recovery-opener-arm-scene-divergent")
    reserved={"rotationIntentSha256":a.sha(raw),"previousSession":prior["session"],
              "nextSession":binding["session"],"priorExitSha256":prior["exitSha256"],
              "priorBirthSha256":prior["birthSha256"],"observeOnlyAfter":True}
    selection=a.enc({"kind":"TEST_RECOVERY_OPENER_SELECT_V1","attempt":binding["attempt"],
                     "session":binding["session"],"intentSha256":a.sha(raw)})
    nonce="opener-session."+binding["session"]
    with lock.origin_lock():
        safe_before_start()
        a.need(book.get(nonce) is None and book.get(prefix+".start-reserved") is None and
               not any(os.path.lexists(k) for k in (SELECTION,INTENT,SIGNATURE,
                   marker_name("birth",binding["attempt"],binding["session"]),
                   marker_name("exit",binding["attempt"],binding["session"]))),
               "test-recovery-opener-arm-mixed-or-reused")
        book.put(nonce,{"attempt":binding["attempt"],"rotationIntentSha256":a.sha(raw)})
        book.put(prefix+".start-reserved",reserved)
        a.write_new(INTENT,raw)
        a.write_new(SIGNATURE,signature)
        a.write_new(SELECTION,selection)
        a.need(a.private(INTENT)==raw and a.private(SIGNATURE)==signature and
               a.private(SELECTION)==selection,"test-recovery-opener-rotation-readback")
        # Final explicit observations; no mutating helper other than the one
        # bounded systemd dispatch after releasing the hook's origin lock.
        a.need(authority.observe_locked_test_binding()==binding and
               authority.observe_ended_test_opener(binding)==prior and
               authority.observe_both_exact_retirements(binding) is True and
               authority.observe_test_opener_inactive(binding) is True and
               not sockets.live_docker_dependents() and
               not any(os.path.lexists(sockets.SCOPE/n) for n in sockets.ALLOWED.values()) and
               int(time.time())<a.obj(raw)["expiresAt"],"test-recovery-opener-prestart-drift")
    try:
        subprocess.run([supervisor.SYSTEMCTL,"start",supervisor.OPENER],
                       timeout=10,capture_output=True,check=True)
    except (OSError,subprocess.SubprocessError) as exc:
        raise dispatcher.Pending("test-recovery-opener-start-outcome-observe-only") from exc
    return "test-recovery-opener-dispatched-await-birth-observation"


def validate_selection(selection,raw,cfg,origin,observed_boot,unit_sha):
    intent=a.obj(raw)
    b=intent["binding"]
    p=intent["prior"]
    a.need(raw==a.enc(rotate.claim(b,p,intent["nextSession"],intent["issuedAt"],intent["expiresAt"])) and
           selection=={"kind":"TEST_RECOVERY_OPENER_SELECT_V1","attempt":b["attempt"],
                        "session":b["session"],"intentSha256":a.sha(raw)} and
           origin["environment"]==b["environment"]=="test" and
           (b["environmentId"],b["generation"],b["journalSha256"],b["objectId"],b["definitionSha256"],b["boot"])==
           (cfg["environmentId"],cfg["generation"],cfg["journalSha256"],cfg["node"],origin["definitionSha256"],observed_boot)
           and origin["objectId"]==cfg["node"] and origin["environmentId"]==cfg["environmentId"] and
           p["unitSha256"]==unit_sha,
           "test-recovery-opener-selection-divergent")
    return intent


def birth_marker(intent,raw,invocation):
    b=intent["binding"]
    return {"kind":"TEST_RECOVERY_OPENER_BIRTH_V1","rotationIntentSha256":a.sha(raw),
            "attempt":b["attempt"],"generation":b["generation"],"journalSha256":b["journalSha256"],
            "node":b["objectId"],"session":b["session"],"invocation":invocation,"boot":b["boot"]}


def run(verb,*,cfg,journal,unit_sha,issuer,invocation,boot,current,live_fields):
    # Caller holds the exact same origin lock and verified installed test unit
    # and unchanged sealed program before selecting this branch.
    def read(name,optional=False):
        a.need(dispatcher.matches(dispatcher.SAFE_NAME,name),"test-recovery-opener-book-path")
        try:
            return a.obj(a.private(BOOK/name,262144))
        except FileNotFoundError:
            if optional:
                return None
            raise

    def snapshot():
        raw=a.private(INTENT,16384)
        sig=a.private(SIGNATURE,128)
        a.verify_signature(rotate.DOMAIN+raw,sig,issuer)
        selection=a.obj(a.private(SELECTION,4096))
        intent=validate_selection(selection,raw,cfg,a.obj(journal),boot,unit_sha)
        b,p=intent["binding"],intent["prior"]
        prefix=registered(b,read)
        # The retirement certificate is recorded before any dispatch of this
        # invocation; same names may not later stand in for the prior session.
        want={"rotationIntentSha256":a.sha(raw),"previousSession":p["session"],
              "nextSession":b["session"],"priorExitSha256":p["exitSha256"],
              "priorBirthSha256":p["birthSha256"],"observeOnlyAfter":True}
        a.need(read(prefix+".opener-rotation.start-reserved")==want and
               read("opener-session."+b["session"])=={
                   "attempt":b["attempt"],"rotationIntentSha256":a.sha(raw)},
               "test-recovery-opener-rotation-not-armed")
        a.need(live_fields()==current and not sockets.live_docker_dependents() and
               current["InvocationID"]==invocation and rotate.hook.INV.fullmatch(invocation) and
               invocation!=p["invocation"] and current["MainPID"]=="0",
               "test-recovery-opener-hook-scene-divergent")
        return raw,intent

    raw,intent=snapshot()
    b=intent["binding"]
    born=marker_name("birth",b["attempt"],b["session"])
    ended=marker_name("exit",b["attempt"],b["session"])
    birth=birth_marker(intent,raw,invocation)
    if verb=="birth":
        a.need(current["ActiveState"]=="activating" and
               intent["issuedAt"]<=int(time.time())<intent["expiresAt"] and
               not any(os.path.lexists(sockets.SCOPE/n) for n in sockets.ALLOWED.values()) and
               not os.path.lexists(born) and not os.path.lexists(ended),
               "test-recovery-opener-birth-conflict")
        a.need(snapshot()==(raw,intent),"test-recovery-opener-birth-drift")
        a.write_new(born,a.enc(birth))
        a.need(a.private(born)==a.enc(birth) and snapshot()==(raw,intent),
               "test-recovery-opener-birth-readback")
        return True

    a.need(verb=="exit" and current["ActiveState"] in {"deactivating","failed"} and
           (current["ExecMainCode"],current["ExecMainStatus"]) in {("1","0"),("2","15")} and
           current["ExecMainPID"].isdigit() and int(current["ExecMainPID"])>1 and
           not Path("/proc",current["ExecMainPID"]).exists() and a.private(born)==a.enc(birth),
           "test-recovery-opener-exit-unproved")
    stop={"kind":"TEST_RECOVERY_OPENER_STOP_V1","birthSha256":a.sha(a.enc(birth)),
          "attempt":b["attempt"],"session":b["session"],"pid":int(current["ExecMainPID"])}
    prefix=BASE/("recovery-opener-stop-"+b["attempt"]+"-"+b["session"])
    stop_raw=a.private(prefix.with_suffix(".json"),8192)
    a.verify_signature(b"odisseu/a6/test-recovery-opener-stop/v1\n"+stop_raw,
                       a.private(prefix.with_suffix(".sig"),128),issuer)
    a.need(stop_raw==a.enc(stop) and snapshot()==(raw,intent) and not os.path.lexists(ended),
           "test-recovery-opener-exit-authorization-divergent")
    a.write_new(ended,a.enc(stop|{"kind":"TEST_RECOVERY_OPENER_EXIT_V1",
                        "systemdCode":current["ExecMainCode"],"systemdStatus":current["ExecMainStatus"]}))
    return True
