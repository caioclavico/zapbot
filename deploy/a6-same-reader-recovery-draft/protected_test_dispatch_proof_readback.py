"""Read exact signed dispatcher attempt and independently observe current proof facts."""
import os
import re

import environment_acceptance as a
import protected_test_installed_activation as activation
import protected_test_runtime_renewal as renewal
import same_node_dispatcher as d

SIG=re.compile(r"[0-9a-f]{128}\Z")


def verified_attempt(book,attempt,issuer,*,historical=False):
    a.need(os.geteuid()==0 and book.locked and d.matches(d.HEX,attempt),
           "test-proof-readback-exact-attempt-required")
    p="attempt."+attempt
    row=book.get(p+".registration")
    auth=book.get(p+".authorization")
    signed=row["registration"]
    raw=a.enc(signed)
    a.need(d.signed_registration(raw)==signed and signed["attempt"]==attempt and
           auth is not None and set(auth)=={"signature","registrationSha256"} and
           d.matches(SIG,auth["signature"]) and auth["registrationSha256"]==a.sha(raw) and
           book.get(p+".registered")=={"registrationSha256":a.sha(a.enc(row))} and
           book.get("nonce."+signed["nonce"])=={"attempt":attempt,"registrationSha256":a.sha(raw)},
           "test-proof-readback-registration-not-admitted")
    sig=bytes.fromhex(auth["signature"])
    a.verify_signature(d.DOMAIN+raw,sig,issuer)
    a.need(a.sha(d.DOMAIN+raw+sig)==row["authorizationSha256"],
           "test-proof-readback-registration-signature-divergent")
    b=d.identity(signed)
    receipts={}
    for step in d.ESTEPS:
        q=p+".step."+step
        reserve=book.get(q+".reserved")
        receipt=book.get(q+".confirmed")
        a.need(reserve is not None and receipt is not None and
               (reserve["attempt"],reserve["step"],reserve["runtime"])==(attempt,step,b) and
               d.matches(d.HEX,reserve["preconditionSha256"]) and
               book.get(q+".dispatch-consumed")=={"reservationSha256":a.sha(a.enc(reserve)),"observeOnlyAfter":True} and
               set(receipt)=={"attempt","step","session","evidenceSha256"} and
               (receipt["attempt"],receipt["step"],receipt["session"])==(attempt,step,b["session"]) and
               d.matches(d.HEX,receipt["evidenceSha256"]),
               "test-proof-readback-step-not-exactly-confirmed")
        receipts[step]=receipt
    done=book.get(p+".concluded")
    if historical:
        a.need(done=={"attempt":attempt,"session":b["session"],"confirmedStepsSha256":a.sha(a.enc(receipts))},
               "test-proof-readback-history-not-concluded")
    else:
        a.need(done is None,"test-proof-readback-attempt-already-concluded")
    return b,receipts,a.sha(a.enc(row))


def observe(generation,review,book,attempt,*,concluded_only=False):
    from protected_test_live_recovery_observation import measure
    base=a.ROOT/"genesis"
    key=a.private(a.AUTH/"issuer.pub",4096)
    trust=a.obj(a.private(a.AUTH/"trust.json"))
    a.need(a.sha(key)==trust["issuerPublicSha256"],"test-proof-readback-issuer-divergent")
    b,receipts,registered=verified_attempt(book,attempt,key,historical=concluded_only)
    snap=activation.snapshot_for_binding("recovery",b)
    a.need(review["environment"]=="test" and
           (b["generation"],b["environmentId"],b["objectId"],b["journalSha256"],b["definitionSha256"])==
           (review["generation"],review["environmentId"],review["node"],review["journalSha256"],review["definitionSha256"]) and
           snap["release"]==generation,
           "test-proof-readback-installed-binding-divergent")
    original_raw,_=renewal.signed_original(base,key)
    active_raw,active=renewal.selected_runtime(base,key)
    active_claim=a.obj(active_raw)
    a.need((active["attempt"],active["scopeSession"])==(attempt,b["session"]) and
           active_claim["kind"]==renewal.KIND,"test-proof-readback-renewal-is-not-current")
    measured=measure(book,b,receipts)
    a.need(verified_attempt(book,attempt,key,historical=concluded_only)==(b,receipts,registered) and
           activation.snapshot_for_binding("recovery",b)==snap and
           renewal.selected_runtime(base,key)==(active_raw,active) and
           (measured["attempt"],measured["scopeSession"],measured["boot"],
            measured["originalSha256"],measured["renewalSha256"],measured["renewalReadIds"],
            measured["receiptsSha256"])==
           (attempt,b["session"],b["boot"],a.sha(original_raw),a.sha(active_raw),
            active_claim["readIds"],a.sha(a.enc(receipts))) and
           all(measured[x] is True for x in ("whatsappReady","chromiumActive","announcerDisabled",
                                             "descriptorObserved","ownedTransportAbsent")),
           "test-proof-readback-measurement-drift")
    return {"binding":b,"originalSha256":a.sha(original_raw),"renewalSha256":a.sha(active_raw),
            "receiptsSha256":a.sha(a.enc(receipts)),"registrationSha256":registered,
            "ownedRetirementSha256":measured["ownedTransportCleanupSha256"],
            "renewalReadIds":active_claim["readIds"]},measured["reads"]
