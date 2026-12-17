"""Dispatcher V2 proof seal, exclusively for the current isolated test attempt.

The seal is an immutable protected ledger member, not a deploy authorization.
No observer takes facts from a command request, and no test proof is copied
into a production generation.
"""
import os

import environment_acceptance as a
import recovery_proof_lifecycle as historical
import same_node_dispatcher as dispatch

KIND="TEST_DISPATCH_RUNTIME_PROOF_V2"
SEAL_KIND="TEST_DISPATCH_RUNTIME_PROOF_SEAL_V2"


def header(attempt,facts):
    a.need(dispatch.matches(dispatch.HEX,attempt) and
           facts["binding"]["attempt"]==attempt and facts["binding"]["environment"]=="test" and
           dispatch.matches(dispatch.HEX,facts["binding"]["session"]),
           "test-proof-v2-exact-dispatch-attempt-required")
    bind=facts["binding"]
    expected={"objectId","environmentId","generation","journalSha256","definitionSha256","attempt","session","boot"}
    a.need(expected<=bind.keys() and all(dispatch.matches(dispatch.HEX,bind[k]) for k in expected-{"boot"}) and
           historical.match(historical.BOOT,bind["boot"]),
           "test-proof-v2-origin-binding-divergent")
    pins=("originalSha256","renewalSha256","receiptsSha256","registrationSha256","ownedRetirementSha256")
    a.need(all(dispatch.matches(dispatch.HEX,facts[k]) for k in pins),"test-proof-v2-observation-digest-invalid")
    return {"schema":KIND,"state":"issued","environment":"test",
            "binding":{k:bind[k] for k in expected},
            **{k:facts[k] for k in pins},
            "scopeCount":bind["scopeCount"],"scopeSha256":bind["scopeSha256"],
            "waSessionSha256":bind["waSessionSha256"],"renewalReadIds":facts["renewalReadIds"],
            "deployApproval":False}


def safe_ids(first,second):
    a.need(type(first) is type(second) is list and len(first)==len(second)==2 and
           all(dispatch.matches(dispatch.HEX,x) for x in first+second) and
           len(set(first+second))==4,"test-proof-v2-fresh-reads-required")


def build_proof(attempt,facts,readings):
    base=header(attempt,facts)
    b=facts["binding"]
    fp=historical.read_pair(readings,b["session"],forbid_new_qr=True)
    a.need(fp==(b["scopeSha256"],b["scopeCount"],b["waSessionSha256"]),
           "test-proof-v2-new-live-scope-or-device-divergent")
    ids=[r["readId"] for r in readings]
    safe_ids(facts["renewalReadIds"],ids)
    return base|{"postRetirementReadIds":ids}


def checked_current(attempt,proof,seal,facts):
    ids=proof["postRetirementReadIds"]
    safe_ids(facts["renewalReadIds"],ids)
    b=facts["binding"]
    expected=header(attempt,facts)|{"postRetirementReadIds":ids}
    a.need(proof==expected and seal=={"kind":SEAL_KIND,"attempt":attempt,"session":b["session"],
           "generation":b["generation"],"boot":b["boot"],"proofSha256":a.sha(a.enc(expected))},
           "test-proof-v2-absent-divergent-or-retired")
    return True


class OwnedSealer:
    def __init__(self,generation,review,book,verify_unit):
        self.generation,self.review,self.book,self.verify_unit=generation,review,book,verify_unit

    def _measure(self,attempt,*,concluded_only=False):
        self.verify_unit()
        a.need(self.book.locked and os.geteuid()==0 and dispatch.matches(dispatch.HEX,attempt),
               "test-proof-v2-service-and-book-required")
        from protected_test_dispatch_proof_readback import observe
        return observe(self.generation,self.review,self.book,attempt,concluded_only=concluded_only)

    def seal(self,attempt):
        with self.book.lock():
            facts,reads=self._measure(attempt)
            prefix="attempt."+attempt+".runtime-proof"
            old=self.book.get(prefix+".body")
            seal=self.book.get(prefix+".sealed")
            if old is not None or seal is not None:
                a.need(old is not None and seal is not None,"test-proof-v2-partial-seal-preserved")
                current=build_proof(attempt,facts,reads)
                a.need(not set(current["postRetirementReadIds"])&set(old["postRetirementReadIds"]),
                       "test-proof-v2-replayed-live-reads")
                return checked_current(attempt,old,seal,facts)
            body=build_proof(attempt,facts,reads)
            again,more=self._measure(attempt)
            building=build_proof(attempt,again,more)
            a.need(again==facts and not set(body["postRetirementReadIds"])&set(building["postRetirementReadIds"]),
                   "test-proof-v2-observations-changed")
            self.book.put(prefix+".body",body)
            b=facts["binding"]
            marker={"kind":SEAL_KIND,"attempt":attempt,"session":b["session"],
                    "generation":b["generation"],"boot":b["boot"],"proofSha256":a.sha(a.enc(body))}
            self.book.put(prefix+".sealed",marker)
            return checked_current(attempt,self.book.get(prefix+".body"),self.book.get(prefix+".sealed"),again)

    def observe(self,binding,receipts):
        attempt=binding["attempt"]
        facts,reads=self._measure(attempt)
        a.need(facts["binding"]==binding and facts["receiptsSha256"]==a.sha(a.enc(receipts)),
               "test-proof-v2-dispatch-scene-divergent")
        prefix="attempt."+attempt+".runtime-proof"
        old=self.book.get(prefix+".body")
        seal=self.book.get(prefix+".sealed")
        a.need(old is not None and seal is not None,"test-proof-v2-no-complete-seal")
        new=build_proof(attempt,facts,reads)
        a.need(not set(new["postRetirementReadIds"])&set(old["postRetirementReadIds"]),
               "test-proof-v2-consumer-reads-not-fresh")
        return checked_current(attempt,old,seal,facts)

    def inspect_concluded_current(self,attempt):
        """Read-only admission for the seal after conclusion, not dispatch."""
        with self.book.lock():
            facts,reads=self._measure(attempt,concluded_only=True)
            prefix="attempt."+attempt+".runtime-proof"
            body=self.book.get(prefix+".body")
            seal=self.book.get(prefix+".sealed")
            a.need(body is not None and seal is not None,
                   "test-proof-v2-no-complete-seal")
            fresh=build_proof(attempt,facts,reads)
            a.need(not set(fresh["postRetirementReadIds"])&set(body["postRetirementReadIds"]),
                   "test-proof-v2-consumer-reads-not-fresh")
            checked_current(attempt,body,seal,facts)
            return {"status":"test-current-runtime-proof-verified","sha256":seal["proofSha256"]}


def owned_sealer(generation,review,book,verify_unit):
    a.need(review["environment"]=="test" and str(generation).endswith("/"+review["generation"]),
           "test-proof-v2-cross-environment-admission")
    return OwnedSealer(generation,review,book,verify_unit)
