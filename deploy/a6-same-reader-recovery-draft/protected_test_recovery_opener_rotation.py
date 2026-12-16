"""Signed, attempt-specific rotation intent; never a legacy opener marker."""
import os
import time

import environment_acceptance as a
import protected_test_opener_hook as hook
from same_node_dispatcher import Pending

DOMAIN=b"odisseu/a6/test-recovery-opener-rotation/v1\n"


def claim(binding, prior, successor, issued, expires):
    """No actual install/start can consume this shape as a legacy marker."""
    a.need(binding["environment"]=="test" and all(a.HEX.fullmatch(binding[x]) for x in
           ("environmentId","generation","attempt","journalSha256","objectId","definitionSha256","session")) and
           prior.keys()=={"boot","unitSha256","invocation","session","birthSha256","exitSha256"} and
           prior["boot"]==binding["boot"] and hook.INV.fullmatch(prior["invocation"]) and
           all(a.HEX.fullmatch(prior[x]) for x in ("unitSha256","session","birthSha256","exitSha256")) and
           prior["birthSha256"]!=prior["exitSha256"] and a.HEX.fullmatch(successor) and successor!=prior["session"] and
           successor==binding["session"] and type(issued) is type(expires) is int and 0<expires-issued<=120,
           "test-recovery-opener-rotation-binding-divergent")
    return {"kind":"TEST_RECOVERY_OPENER_ROTATION_INTENT_V1","binding":binding,
            "prior":prior,"nextSession":successor,"issuedAt":issued,"expiresAt":expires}


def check_observed_intent(book, authority, binding, raw, signature, *, clock=time.time):
    """Authenticate an exact intent against the real retired predecessor."""
    a.need(os.geteuid()==0 and book.locked and binding["environment"]=="test" and
           authority.observe_locked_test_binding()==binding and authority.observe_no_legacy_lane() is True and
           not os.path.lexists(hook.LEGACY),"test-recovery-opener-rotation-authority")
    got=a.obj(raw)
    prior=authority.observe_ended_test_opener(binding)
    expected=claim(binding,prior,got["nextSession"],got["issuedAt"],got["expiresAt"])
    a.need(raw==a.enc(expected) and expected["issuedAt"]<=int(clock())<expected["expiresAt"] and
           type(signature) is bytes and len(signature)==64 and
           authority.verify_lab_enrollment_authority(DOMAIN+raw,signature) is True,
           "test-recovery-opener-rotation-signature")
    cfg=authority.observe_registered_test_opener_contract(binding)
    a.need(all(cfg[k]==v for k,v in {"environmentId":binding["environmentId"],
        "generation":binding["generation"],"journalSha256":binding["journalSha256"],
        "node":binding["objectId"],"unitSha256":prior["unitSha256"],"session":prior["session"]}.items()) and
        authority.observe_ended_test_opener(binding)==prior and
        authority.observe_locked_test_binding()==binding,
        "test-recovery-opener-installed-contract-diverged")
    return expected


def admit_observed_intent(book, authority, binding, raw, signature, *, clock=time.time):
    expected=check_observed_intent(book,authority,binding,raw,signature,clock=clock)
    prefix="attempt."+binding["attempt"]+".opener-rotation"
    a.need(book.get(prefix+".intent") is None and not authority.observe_mixed_opener_markers(binding),
           "test-recovery-opener-rotation-replayed-or-mixed-markers")
    book.put(prefix+".intent",{"intentSha256":a.sha(raw),"prior":expected["prior"],
                              "nextSession":binding["session"],"state":"pending-no-hook-admission"})
    raise Pending("test-recovery-opener-intent-recorded-not-armed")


def select_recovery_birth(raw, signature, *, authority, binding, cfg, admitted, prior,
                          observed_invocation, observed_boot, fields, now):
    """Validate the revised test-only wrapper's birth branch, with no writes.

    The wrapper must read public key, fixed private record and locked ledger
    via its official service path; the authority independently rereads both
    predecessor markers and proves no conflicting mode/marker on this boot.
    """
    got=a.obj(raw)
    exact=claim(binding,prior,got["nextSession"],got["issuedAt"],got["expiresAt"])
    fact={"intentSha256":a.sha(raw),"prior":prior,"nextSession":binding["session"],
          "state":"pending-no-hook-admission"}
    a.need(raw==a.enc(exact) and admitted==fact and
           type(now) is int and exact["issuedAt"]<=now<exact["expiresAt"] and
           type(signature) is bytes and len(signature)==64 and
           authority.verify_lab_enrollment_authority(DOMAIN+raw,signature) is True and
           authority.observe_ended_test_opener(binding)==prior and
           authority.observe_mixed_opener_markers(binding) is False and
           all(cfg[k]==v for k,v in {"environmentId":binding["environmentId"],
               "generation":binding["generation"],"journalSha256":binding["journalSha256"],
               "node":binding["objectId"],"unitSha256":prior["unitSha256"],"session":prior["session"]}.items()) and
           observed_boot==binding["boot"] and hook.INV.fullmatch(observed_invocation) and
           observed_invocation!=prior["invocation"] and fields["InvocationID"]==observed_invocation and
           fields["MainPID"]=="0" and fields["ActiveState"]=="activating",
           "test-recovery-opener-birth-selection-refused")
    birth={"kind":"TEST_RECOVERY_OPENER_BIRTH_V1","rotationIntentSha256":a.sha(raw),
           "attempt":binding["attempt"],"generation":binding["generation"],
           "journalSha256":binding["journalSha256"],"node":binding["objectId"],
           "session":binding["session"],"invocation":observed_invocation,"boot":observed_boot}
    return ("recovery-opener-birth-"+binding["attempt"]+"-"+binding["session"]+".json",birth)
