"""Signed, exact test-only implementation batch, checked before effects."""
import re

import environment_acceptance as a

DOMAIN = b"odisseu/a6/test-envelope-implementation-batch/v1\n"
NAME = re.compile(r"[a-z0-9][a-z0-9_.-]{0,100}\Z")
# Exact reviewed migration group, not an arbitrary list chosen by an issuer.
# Recovery includes its runtime and proof readback, plus the successor observer.
CHANGED = frozenset({
    "protected_dispatch_generation_entry.py", "protected_test_dispatch_service.py",
    "protected_test_first_open_authority.py", "protected_test_opener_hook.py",
    "protected_test_opener_reservation.py", "protected_test_post_pair_baseline.py",
    "same_node_runtime_binding.py", "protected_test_pre_restart_opener.py",
    "protected_test_retirement_readback.py", "protected_test_successor_measurement.py",
    "protected_test_dispatch_proof_readback.py",
})
ADDED = frozenset({
    "protected_test_atomic_activation.py", "protected_test_installed_activation.py",
    "protected_test_role_transition.py", "test_node_definition_phase_contract.py",
    "test_active_origin_reenrollment_preflight.py", "test_bootstrap_diagnostic_contract.py",
})
DELTA = CHANGED | ADDED
FIELDS = {"kind","environment","environmentId","journalSha256","baseGeneration",
          "candidateGeneration","basePortableSha256","candidatePortableSha256",
          "transaction","inputs"}


def _hex(value):
    return isinstance(value,str) and a.HEX.fullmatch(value) is not None


def _inventory(obj):
    return type(obj) is dict and all(isinstance(k,str) and NAME.fullmatch(k) and _hex(v)
                                     for k,v in obj.items())


def read_batch(raw, sig, *, issuer, issuer_sha, environment_id, journal, observed_generation,
               candidate_generation, base_portable, base_portable_sig, candidate_portable,
               candidate_portable_sig, base_members,
               candidate_members, read_base, read_candidate):
    """Read and verify complete byte sets; receive only fixed protected readers."""
    a.need(_hex(issuer_sha) and a.sha(issuer)==issuer_sha,"test-batch-issuer-divergent")
    a.verify_signature(DOMAIN+raw,sig,issuer)
    a.verify_signature(base_portable,base_portable_sig,issuer)
    a.verify_signature(candidate_portable,candidate_portable_sig,issuer)
    r=a.obj(raw)
    j=a.obj(journal)
    old,new=a.obj(base_portable),a.obj(candidate_portable)
    a.need(r.keys()==FIELDS and a.enc(r)==raw and
           r["kind"]=="TEST_ENVELOPE_IMPLEMENTATION_BATCH_V1" and r["environment"]=="test" and
           a.enc(old)==base_portable and a.enc(new)==candidate_portable and
           old["kind"]==new["kind"]=="TEST_GENESIS_PORTABLE_REVIEW_V1" and
           (r["environmentId"],j["environmentId"],old["environmentId"],new["environmentId"])==
           (environment_id,)*4 and j["environment"]=="test" and
           all(_hex(r[k]) for k in FIELDS-{"kind","environment","inputs"}) and
           r["journalSha256"]==a.sha(journal) and
           (r["baseGeneration"],r["candidateGeneration"])==(observed_generation,candidate_generation) and
           observed_generation!=candidate_generation and
           r["basePortableSha256"]==a.sha(base_portable) and
           r["candidatePortableSha256"]==a.sha(candidate_portable),
           "test-batch-lineage-divergent")
    guards=old["guardDisposition"]
    immutable={k for k,v in guards.items() if v=="code"}
    immutable|={"a6_post_v3_upgrade.py","a6_production_deploy.py","a6_supervised_deploy.py"}
    a.need(old["guardDisposition"]==new["guardDisposition"] and len(guards)==72 and
           len(immutable)==40 and len(set(old["files"])&{"launcher","a6-root-backup"})==1 and
           len(set(new["files"])&{"launcher","a6-root-backup"})==1,
           "test-batch-guard-disposition-divergent")
    immutable|=set(old["files"])&{"launcher","a6-root-backup"}
    a.need(all(k in old["files"] and k in new["files"] and old["files"][k]==new["files"][k]
               for k in immutable),"test-batch-sealed-component-divergent")
    before,after=old["implementation"],new["implementation"]
    a.need(_inventory(before) and _inventory(after) and _inventory(r["inputs"]) and
           CHANGED<=before.keys() and ADDED.isdisjoint(before) and
           set(after)==set(before)|ADDED and set(r["inputs"])==DELTA and
           set(base_members)==set(before) and set(candidate_members)==set(after),
           "test-batch-module-closure-divergent")
    changed={k for k in after if before.get(k)!=after[k]}
    a.need(changed==DELTA and r["inputs"]=={k:after[k] for k in DELTA},
           "test-batch-not-exact-signed-delta")
    a.need(all(a.sha(read_base(k))==v for k,v in before.items()) and
           all(a.sha(read_candidate(k))==v for k,v in after.items()),
           "test-batch-package-byte-divergent")
    return r
