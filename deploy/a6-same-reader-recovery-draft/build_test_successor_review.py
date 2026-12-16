"""Offline rendering and closure of a detached isolated test successor review."""
import build_test_review_package as base_builder
import environment_acceptance as a
import environment_approval as approval
import host_genesis_entry as genesis
import protected_test_dispatch_service as dispatch
import protected_test_generation_readback as readback
import protected_test_successor_admission as admission
import test_dispatch_unit_contract as unit

NAMES={"portable-review","opener-contract","dispatcher-review","dispatcher-authority","rollback-role","test-panel-approval"}


def _verify_reviews(reviews,issuer):
    a.need(reviews.keys()==admission.FIXED_REVIEW_FILES,"test-successor-offline-base-review-members")
    for n in NAMES:
        raw=reviews[n+".json"]
        base_builder.exact(raw)
        a.verify_signature((dispatch.AUTHORITY_DOMAIN if n=="dispatcher-authority" else b"")+raw,
                           reviews[n+".sig"],issuer)


def render_panel(raw,signature,issuer,*,environment,enrollment,journal,generation,session):
    a.verify_signature(raw,signature,issuer)
    base=approval.require_valid_panel(enrollment,environment,journal,raw)
    reference="test-approval-"+a.sha(a.enc({"domain":"test-successor-panel/v1",
        "baseApprovalSha256":a.sha(raw),"environmentId":environment,"generation":generation,
        "journalSha256":a.sha(journal),"session":session}))
    new=a.enc(base|{"approvalReference":reference})
    a.need(new!=raw,"test-successor-offline-panel-reference-reused")
    approval.require_valid_panel(enrollment,environment,journal,new)
    return new


def render_successor(*,base_generation_raw=None,base_reviews,base_implementation,candidate_helper,
                     candidate_session,origin_inputs,base_panel_raw,base_panel_sig):
    issuer=origin_inputs["export"]["issuerPublic"]
    # Authenticate the issuer against the separately trusted lab pin before
    # evaluating any reviewer credentials supplied by the caller.
    a.need(a.sha(issuer)==origin_inputs["trusted_issuer_sha256"],"test-successor-offline-issuer-divergent")
    _verify_reviews(base_reviews,issuer)
    manifest=base_builder.exact(base_reviews["portable-review.json"])
    old=base_builder.exact(base_reviews["opener-contract.json"])
    old_role=base_builder.exact(base_reviews["rollback-role.json"])
    a.need(type(candidate_helper) is bytes and 0<len(candidate_helper)<=2*1024*1024 and
           base_implementation[admission.HELPER]!=candidate_helper and candidate_session!=old["session"],
           "test-successor-offline-no-distinct-helper-or-session")
    baseline=base_builder.build_review(**origin_inputs,implementation=base_implementation,opener_session=old["session"])
    a.need(all(base_reviews[n+".json"]==raw for n,raw in baseline["records"].items()) and
           all(base_reviews[n]==raw for n,raw in baseline["units"].items()) and
           old_role.keys()=={"kind","environment","environmentId","generation","journalSha256",
                            "objectId","definitionSha256","imageDigest"} and
           old_role["kind"]=="TEST_ORIGIN_STOPPED_ROLLBACK_V1" and old_role["environment"]=="test" and
           (old_role["environmentId"],old_role["generation"],old_role["journalSha256"])==
           (old["environmentId"],baseline["generation"],old["journalSha256"]) and
           old_role["objectId"]!=old["node"] and all(a.HEX.fullmatch(old_role[k]) for k in
               ("objectId","definitionSha256")) and old_role["imageDigest"].startswith("sha256:") and
           a.HEX.fullmatch(old_role["imageDigest"][7:]),"test-successor-offline-base-generation-divergent")
    if base_generation_raw is not None:
        _check_base_manifest(base_generation_raw,baseline,base_reviews,manifest)
    modified=base_implementation|{admission.HELPER:candidate_helper}
    rendered=base_builder.build_review(**origin_inputs,implementation=modified,opener_session=candidate_session)
    a.need(rendered["generation"]!=baseline["generation"],"test-successor-offline-generation-reused")
    next_portable=base_builder.exact(rendered["records"]["portable-review"])
    a.need({k for k in manifest["implementation"] if manifest["implementation"][k]!=
            next_portable["implementation"][k]}=={admission.HELPER} and
           {k for k in manifest["files"] if manifest["files"][k]!=next_portable["files"][k]}=={unit.ENTRY},
           "test-successor-offline-unapproved-delta")
    candidate_role=a.enc(old_role|{"generation":rendered["generation"]})
    panel=render_panel(base_panel_raw,base_panel_sig,issuer,environment=old["environmentId"],
                      enrollment=manifest["enrollmentSha256"],journal=origin_inputs["export"]["journal"],
                      generation=rendered["generation"],session=candidate_session)
    return {"supervisorUnit":origin_inputs["supervisor_unit"],"basePanel":(base_panel_raw,base_panel_sig),"candidatePanel":panel,"base":baseline,"baseRaw":base_generation_raw,"journal":origin_inputs["export"]["journal"],"baseReviews":base_reviews,"issuer":issuer,
            "candidate":rendered,"candidateHelper":candidate_helper,
            "baseHelper":base_implementation[admission.HELPER],
            "credentialMessages":rendered["signatureMessages"]|{"rollback-role":candidate_role,"test-panel-approval":panel},
            "candidateRecords":rendered["records"]|{"rollback-role":candidate_role,"test-panel-approval":panel}}


def _check_base_manifest(raw,base_bundle,base_reviews,portable):
    m=readback.expected_inputs(base_bundle["generation"],raw,portable["guardDisposition"],portable["units"])
    a.need(m["openerContract"]==base_builder.exact(base_reviews["opener-contract.json"]) and
           m["dispatcherContract"]==base_builder.exact(base_reviews["dispatcher-review.json"]) and
           all(m["files"].get(n)==[v["sha256"],v["mode"]] for n,v in portable["files"].items()),
           "test-successor-offline-base-manifest-divergent")
    return m


def assemble_successor(prepared,*,candidate_signatures,candidate_generated,generation_manifest_readback,base_generation_readback,
                       stable_base,updater,transaction,commit):
    a.need(candidate_signatures.keys()==NAMES and stable_base.keys()==admission.STABLE_BASE and
           updater.keys()==admission.UPDATER and a.HEX.fullmatch(transaction) and type(commit) is bool and
           candidate_generated.keys()==genesis.GENERATED,"test-successor-offline-bundle-members")
    signed_reviews=prepared["candidate"]["units"].copy()
    for n in NAMES:
        raw=prepared["candidateRecords"][n]
        signature=candidate_signatures[n]
        a.verify_signature(prepared["credentialMessages"][n],signature,prepared["issuer"])
        signed_reviews[n+".json"]=raw
        signed_reviews[n+".sig"]=signature
    c=prepared["candidate"]
    cm=base_builder.exact(c["records"]["portable-review"])
    cg=base_builder.exact(c["records"]["opener-contract"])
    cr=base_builder.exact(c["records"]["dispatcher-review"])
    generation={}
    files={}
    for n,raw in c["payloads"].items():
        pin=cm["files"][n]
        files[n]=[pin["sha256"],pin["mode"]]
        generation["generation/"+n]=raw
    for n,record in candidate_generated.items():
        a.need(type(record) is tuple and len(record)==2 and type(record[0]) is bytes and 0<len(record[0])<=8*1024*1024
               and type(record[1]) is int and (record[1] in (0o600,0o644,0o700,0o755) or
                    (n=="guarded/operational.sudoers" and record[1]==0o440)),
               "test-successor-offline-generated-unmeasured-shape")
        raw,mode=record
        files[n]=[a.sha(raw),mode]
        generation["generation/"+n]=raw
    candidate_raw=a.enc({"files":files,"generation":c["generation"],"openerUnitSha256":cm["units"][unit.OPENER],
                         "openerContract":cg,"dispatcherContract":cr})
    a.need(candidate_raw==generation_manifest_readback,
           "test-successor-offline-candidate-generation-readback-divergent")
    candidate=readback.expected_inputs(c["generation"],candidate_raw,cm["guardDisposition"],cm["units"])
    base_raw=base_generation_readback
    a.need(type(base_raw) is bytes and (prepared["baseRaw"] is None or prepared["baseRaw"]==base_raw),
           "test-successor-offline-base-readback-divergent")
    old_portable=base_builder.exact(prepared["baseReviews"]["portable-review.json"])
    base=_check_base_manifest(base_raw,prepared["base"],prepared["baseReviews"],old_portable)
    def sigset(raw,reviews,units,helper):
        return {"generationManifestSha256":a.sha(raw),"units":units,
                "reviews":{n:a.sha(v) for n,v in reviews.items()},"helperSha256":a.sha(helper)}
    review={"kind":admission.KIND,"environment":"test","environmentId":cg["environmentId"],
            "originJournalSha256":cg["journalSha256"],"transaction":transaction,
            "baseGeneration":base["generation"],"candidateGeneration":candidate["generation"],
            "base":sigset(base_raw,prepared["baseReviews"],old_portable["units"],prepared["baseHelper"]),
            "candidate":sigset(candidate_raw,signed_reviews,cm["units"],prepared["candidateHelper"]),
            "stableBase":{n:a.sha(v) for n,v in stable_base.items()},"commitRequested":commit,
            "updater":{n:a.sha(v) for n,v in updater.items()}}
    admission.checked_delta(review,base,candidate,cm["guardDisposition"])
    scope=admission.credential_scope(base_generation=base["generation"],generation=candidate["generation"],
        ident=cg["environmentId"],journal=prepared["journal"],session=cg["session"],
        review_pins=review["candidate"]["reviews"],
        provenance={n:review["stableBase"][n] for n in admission.PROVENANCE})
    review["candidateCredentialScopeSha256"]=a.sha(scope)
    raw=a.enc(review)
    members={"review.json":raw,"candidate-credential-scope.json":scope}
    for label,graw,reviews,helper in (("base",base_raw,prepared["baseReviews"],prepared["baseHelper"]),
                                     ("candidate",candidate_raw,signed_reviews,prepared["candidateHelper"])):
        members[label+"/generation-manifest.json"]=graw
        members[label+"/helper.py"]=helper
        members.update({label+"/reviews/"+n:v for n,v in reviews.items()})
    members["base/units/"+unit.NAME]=prepared["baseReviews"]["dispatcher.unit"]
    members["base/units/"+unit.OPENER]=prepared["baseReviews"]["opener.unit"]
    members["candidate/units/"+unit.NAME]=signed_reviews["dispatcher.unit"]
    members["candidate/units/"+unit.OPENER]=signed_reviews["opener.unit"]
    for label in ("base","candidate"):
        members[label+"/units/"+unit.SUPERVISOR]=prepared["supervisorUnit"]
    members.update({"candidate/"+n:v for n,v in generation.items()})
    return {"review":raw,"signatureMessage":admission.DOMAIN+raw,"members":members,
            "credentialScopeMessageToSign":admission.SCOPE_DOMAIN+scope,
            "candidateMemberModes":{n:pin[1] for n,pin in files.items()}}
