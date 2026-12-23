"""Initial lifecycle recipes of a test origin; none grants proof or activation."""
import re

import environment_acceptance as a
import environment_origin_fact_recipes as declarative

COMPLETED="guarded/completed_entry.py"
SCOPE="guarded/promoted_scope.py"
VOLUNTARY="guarded/voluntary-deploy-evidence.json"
RECORDS=frozenset({COMPLETED,SCOPE,VOLUNTARY})
HEX=re.compile(r"[a-f0-9]{64}\Z")


def render(manifest,ident,journal,generation,opener):
    attempt=a.obj(journal)
    a.need(attempt["environment"]=="test" and attempt["environmentId"]==ident and
           attempt["objectId"]==opener["node"] and opener["environmentId"]==ident and
           opener["generation"]==generation and opener["journalSha256"]==a.sha(journal) and
           all(isinstance(x,str) and HEX.fullmatch(x) for x in
               (ident,generation,attempt["objectId"],attempt["definitionSha256"],opener["session"],
                manifest["enrollmentSha256"],attempt["planSha256"])),
           "test-initial-recovery-binding-divergent")
    bind={"environmentId":ident,"generation":generation,"originJournalSha256":a.sha(journal),
          "enrollmentSha256":manifest["enrollmentSha256"],"objectId":attempt["objectId"],
          "definitionSha256":attempt["definitionSha256"],"initialOpenerSession":opener["session"]}
    unfinished={"state":"pending","mayAuthorize":"no"}
    members={
      COMPLETED:(declarative.encode(COMPLETED,bind,unfinished|{"completionWitness":"absent"}),0o600),
      SCOPE:(declarative.encode(SCOPE,bind,unfinished|{"baseline":"not-observed",
                         "productionCountImported":"no","acceptedMeasurements":"zero"}),0o600),
      VOLUNTARY:(a.enc({"kind":"TEST_VOLUNTARY_EXIT_EVIDENCE_PENDING_V1","environment":"test","state":"pending",
                       "binding":bind,"planSha256":attempt["planSha256"],"witnessSha256":None,
                       "exitStatus":None,"proofIssued":False,"mayAuthorize":False}),0o600)
    }
    return members


def require_emitted_voluntary(raw,origin_binding,authorized_measurement_digest):
    # This is the test evidence consumer, not a writer or a way to approve
    # arbitrary source input. The caller must supply an independent measured
    # witness digest from the protected test observer tied to the live attempt.
    d=a.obj(raw)
    a.need(isinstance(authorized_measurement_digest,str) and HEX.fullmatch(authorized_measurement_digest) and
           set(d)=={"kind","environment","state","binding","witnessSha256","exitStatus","proofIssued"} and
           d["kind"]=="TEST_VOLUNTARY_EXIT_EVIDENCE_ISSUED_V1" and d["environment"]=="test" and
           d["state"]=="issued" and d["binding"]==origin_binding and d["proofIssued"] is True and
           d["witnessSha256"]==authorized_measurement_digest and type(d["exitStatus"]) is int and d["exitStatus"]==0,
           "test-voluntary-evidence-not-issued")
    return d
