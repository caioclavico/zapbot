"""Detached test-only update review, independent from empty-host enrollment."""
import environment_acceptance as a
import host_genesis_entry as genesis
import test_dispatch_unit_contract as units

DOMAIN=b"odisseu/a6/test-registered-successor/v1\n"
KIND="TEST_REGISTERED_SUCCESSOR_REVIEW_V1"
FIXED_REVIEW_FILES=frozenset({"portable-review.json","portable-review.sig",
 "opener-contract.json","opener-contract.sig","opener.unit",
 "dispatcher-review.json","dispatcher-review.sig","dispatcher.unit",
 "dispatcher-authority.json","dispatcher-authority.sig","rollback-role.json","rollback-role.sig"})
HELPER="protected_dispatch_generation_entry.py"
STABLE_BASE=frozenset({"test-panel-approval.json","test-panel-approval.sig",
 "oci-build-roles.json","oci-build-roles.sig","oci-native-source.json","oci-native-source.sig",
 "enrollment.json","enrollment.sig","node-role.json","node-role.sig","accepted.json"})
KEYS={"kind","environment","environmentId","originJournalSha256","transaction",
      "baseGeneration","candidateGeneration","base","candidate","stableBase","commitRequested","updater"}


def hex64(x):
    return isinstance(x,str) and bool(a.HEX.fullmatch(x))


def _pins(value,names):
    return isinstance(value,dict) and value.keys()==names and all(hex64(v) for v in value.values())


UPDATER=frozenset({"protected_test_registered_successor.py","protected_test_successor_systemd.py",
 "protected_test_successor_admission.py","protected_test_update_transaction.py","protected_test_generation_readback.py"})
 
def read_review(raw,sig,issuer,ident,journal):
    a.verify_signature(DOMAIN+raw,sig,issuer)
    r=a.obj(raw)
    origin=a.obj(journal)
    a.need(a.enc(r)==raw and r.keys()==KEYS and r["kind"]==KIND and
           r["environment"]==origin["environment"]=="test" and
           r["environmentId"]==origin["environmentId"]==ident and
           r["originJournalSha256"]==a.sha(journal) and
           all(hex64(r[k]) for k in ("environmentId","transaction","baseGeneration","candidateGeneration")) and
           r["baseGeneration"]!=r["candidateGeneration"] and type(r["commitRequested"]) is bool and
           _pins(r["updater"],UPDATER),
           "test-successor-admission-environment-or-generation")
    for label in ("base","candidate"):
        fact=r[label]
        a.need(type(fact) is dict and set(fact)=={"generationManifestSha256","units","reviews","helperSha256"} and
               hex64(fact["generationManifestSha256"]) and hex64(fact["helperSha256"]) and
               _pins(fact["units"],units.UNITS) and _pins(fact["reviews"],FIXED_REVIEW_FILES),
               "test-successor-admission-partial-review")
    a.need(r["candidate"]["units"][units.SUPERVISOR]==r["base"]["units"][units.SUPERVISOR] and
           _pins(r["stableBase"],STABLE_BASE),"test-successor-admission-stable-base")
    return r


def checked_delta(r,base,candidate,distribution):
    immutable={n for n,x in distribution.items() if x=="code"}|set(genesis.EXECUTORS)|{"launcher"}
    a.need(len(distribution)==72 and len(immutable)==41 and
           candidate["files"].keys()==base["files"].keys() and immutable<=base["files"].keys() and
           all(base["files"][n]==candidate["files"][n] for n in immutable) and
           base["generation"]==r["baseGeneration"] and candidate["generation"]==r["candidateGeneration"] and
           base["files"][units.ENTRY]==[r["base"]["helperSha256"],units.ENTRY_MODE] and
           candidate["files"][units.ENTRY]==[r["candidate"]["helperSha256"],units.ENTRY_MODE],
           "test-successor-guard-or-launcher-byte-drift")
    return immutable


def transaction_record(r,raw):
    return {k:r[k] for k in ("environment","environmentId","originJournalSha256","transaction",
                              "baseGeneration","candidateGeneration")}|{"reviewSha256":a.sha(raw)}
