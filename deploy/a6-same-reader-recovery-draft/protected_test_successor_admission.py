"""Detached test-only update review, independent from empty-host enrollment."""
import environment_acceptance as a
import host_genesis_entry as genesis
import test_dispatch_unit_contract as units

DOMAIN=b"odisseu/a6/test-registered-successor/v1\n"
KIND="TEST_REGISTERED_SUCCESSOR_REVIEW_V1"
FIXED_REVIEW_FILES=frozenset({"portable-review.json","portable-review.sig",
 "opener-contract.json","opener-contract.sig","opener.unit",
 "dispatcher-review.json","dispatcher-review.sig","dispatcher.unit",
 "dispatcher-authority.json","dispatcher-authority.sig","rollback-role.json","rollback-role.sig",
 "test-panel-approval.json","test-panel-approval.sig"})
HELPER="protected_dispatch_generation_entry.py"
STABLE_BASE=frozenset({"oci-build-roles.json","oci-build-roles.sig","oci-native-source.json","oci-native-source.sig",
 "enrollment.json","enrollment.sig","node-role.json","node-role.sig","accepted.json"})
KEYS={"kind","environment","environmentId","originJournalSha256","transaction",
      "baseGeneration","candidateGeneration","base","candidate","stableBase","commitRequested","updater",
      "candidateCredentialScopeSha256"}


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
           r["baseGeneration"]!=r["candidateGeneration"] and hex64(r["candidateCredentialScopeSha256"]) and
           type(r["commitRequested"]) is bool and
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


SCOPE_DOMAIN=b"odisseu/a6/test-successor-credential-scope/v1\n"
PROVENANCE=frozenset({"oci-build-roles.json","oci-build-roles.sig","oci-native-source.json","oci-native-source.sig"})


def credential_scope(*,base_generation,generation,ident,journal,session,review_pins,provenance):
    origin=a.obj(journal)
    a.need(origin["environment"]=="test" and origin["environmentId"]==ident and
           base_generation!=generation and all(hex64(v) for v in (base_generation,generation,ident,session,
                              origin["objectId"],origin["definitionSha256"],origin["imageDigest"])) and
           _pins(review_pins,FIXED_REVIEW_FILES) and _pins(provenance,PROVENANCE),
           "test-successor-credential-generation-or-environment-divergent")
    return a.enc({"kind":"TEST_SUCCESSOR_CREDENTIAL_SCOPE_V1","environment":"test",
        "environmentId":ident,"baseGeneration":base_generation,"generation":generation,
        "originJournalSha256":a.sha(journal),"session":session,"objectId":origin["objectId"],
        "definitionSha256":origin["definitionSha256"],"imageDigest":origin["imageDigest"],
        "reviews":review_pins,"previouslyAttestedProvenance":provenance})


def verify_credential_scope(raw,sig,issuer,review,ident,journal,session):
    a.verify_signature(SCOPE_DOMAIN+raw,sig,issuer)
    expected=credential_scope(base_generation=review["baseGeneration"],generation=review["candidateGeneration"],
        ident=ident,journal=journal,session=session,review_pins=review["candidate"]["reviews"],
        provenance={n:review["stableBase"][n] for n in PROVENANCE})
    a.need(raw==expected and a.sha(raw)==review["candidateCredentialScopeSha256"],
           "test-successor-credential-scope-not-exact-candidate")
    return True


def check_generated_bindings(*,read_member,manifest,ident,enrollment,journal,panel_raw,opener_unit):
    """Check host/generation anchors in addition to the complete byte catalog."""
    import environment_approval as approval
    import environment_origin_contract as origin
    import recovery_proof_lifecycle as proof
    import test_origin_isolation as isolation
    j=a.obj(journal)
    a.need(j["environment"]=="test" and j["environmentId"]==ident,
           "test-successor-generated-journal-divergent")
    files=manifest["files"]
    origin.verify_binding("test",ident,read_member(genesis.BINDING),journal,files[genesis.BINDING][0])
    common={"environment":"test","environmentId":ident,"transaction":j["transaction"],
            "journalSha256":a.sha(journal)}
    a.need(read_member(genesis.BASELINE)==a.enc(common|{"planSha256":j["planSha256"],"backupSha256":j["backupSha256"]}) and
           read_member(genesis.ROLE)==a.enc(common|{"objectId":j["objectId"],"imageDigest":j["imageDigest"]}),
           "test-successor-generated-node-or-baseline-divergent")
    p=approval.require_valid_panel(enrollment,ident,journal,panel_raw)
    a.need(read_member(approval.APPROVED_TEXT)==approval.SYNTHETIC_TEXT and
           read_member(approval.APPROVED_READER)==approval.render_reader(p,panel_raw) and
           read_member("guarded/odisseu-a6-scope-opener.service")==opener_unit and
           read_member(isolation.SUDO_POLICY)==isolation.sudo_record(ident,journal)[isolation.SUDO_POLICY][0] and
           files[isolation.SUDO_POLICY][1]==0o440,
           "test-successor-generated-panel-unit-or-no-sudo-divergent")
    bind={"environmentId":ident,"generation":manifest["generation"],"originJournalSha256":a.sha(journal),
          "enrollmentSha256":enrollment,"objectId":j["objectId"],"definitionSha256":j["definitionSha256"]}
    a.need(proof.check_pending(read_member(proof.PROOF),bind,files[proof.PROOF][0]),
           "test-successor-generated-proof-not-pending")
    return True
