"""Render pending test records from admitted, observed inputs without touching systemd."""
import environment_acceptance as a
import environment_approval as approval
import environment_build_role_recipes as build
import environment_native_identity_recipes as source
import environment_origin_fact_recipes as facts
import environment_recovery_initial_records as pending_lifecycle
import environment_recovery_entry_recipes as entries
import environment_rollback_binding_recipes as rollback
import environment_runtime_recipes as runtime
import environment_test_registration_recipes as registration
import host_genesis_entry as genesis
import origin_readback_adapter as docker
import recovery_proof_lifecycle as proof
import test_build_provenance as provenance
import test_opener_contract as opener
import test_origin_isolation as isolation


def render(*,m,journal,evidence,row,portable,opener_record,opener_unit,panel_raw,
           signed_roles_raw,attested_roles,native_source_raw,oci_labels,rollback_raw,rollback_row):
    plan,backup,node,attempt=evidence
    ident=attempt["environmentId"]
    enrollment=m["enrollmentSha256"]
    a.need(a.enc(attempt)==journal and all(x["environment"]=="test" and x["environmentId"]==ident
           for x in evidence) and node["announcerDisabled"] is True and
           set(portable)==set(m["files"]),"test-successor-measured-enrollment-divergent")
    for n,raw in portable.items():
        a.need(a.sha(raw)==m["files"][n]["sha256"],"test-successor-portable-member-drift")
    _,generation=opener.check(m,ident,journal,opener_record,opener_unit)
    common={"environment":"test","environmentId":ident,"transaction":attempt["transaction"]}
    binding=a.enc(common|{"requestSha256":attempt["requestSha256"],"attemptSha256":a.sha(journal)})
    panel=approval.require_valid_panel(enrollment,ident,journal,panel_raw)
    records={
        genesis.BINDING:(binding,0o600),
        genesis.BASELINE:(a.enc(common|{"journalSha256":a.sha(journal),"planSha256":attempt["planSha256"],
                                       "backupSha256":attempt["backupSha256"]}),0o600),
        genesis.ROLE:(a.enc(common|{"journalSha256":a.sha(journal),"objectId":node["objectId"],
                                    "imageDigest":node["imageDigest"]}),0o600),
        approval.APPROVED_TEXT:(approval.SYNTHETIC_TEXT,0o600),
        approval.APPROVED_READER:(approval.render_reader(panel,panel_raw),0o644),
        runtime.DEFINITION:(a.enc(runtime.project_reader_definition(row,portable[runtime.DEFINITION_CODE])),0o644),
        runtime.OPENER_UNIT:(opener_unit,0o644)}
    records.update(facts.render(m,ident,journal,generation,evidence,row))
    common={"environment":"test","environmentId":ident,"enrollmentSha256":enrollment,
            "originJournalSha256":a.sha(journal)}
    pid=build.check_statement(a.obj(signed_roles_raw),ident,enrollment,journal,row["Image"])
    a.need(attested_roles.keys()==set(build.ROLES) and
           all(all(h==attested_roles[n][k] for k,h in item.items()) for n,item in pid.items()),
           "test-successor-previous-role-attestation-divergent")
    scope=common|{"signedRoleStatementSha256":a.sha(signed_roles_raw)}
    records[build.PAIR]=(a.enc(scope|{"kind":"TEST_LOCAL_RELEASE_PAIR_V1",
                                     "artifacts":{k:attested_roles[k] for k in ("node","jvm")}}),0o600)
    records[build.ROLLBACK]=(a.enc(scope|{"kind":"TEST_LOCAL_ROLLBACK_OCI_V1","role":"rollback",
                                         "artifact":attested_roles["rollback"]}),0o600)
    node_attestation=attested_roles["node"]
    records[provenance.RECORD]=(a.enc(common|{"kind":provenance.KIND,"objectId":attempt["objectId"],
                "definitionSha256":attempt["definitionSha256"],**node_attestation}),0o600)
    source.check_source(native_source_raw,ident,enrollment,journal,node_attestation["manifestDigest"],oci_labels)
    records[source.NATIVE_SOURCE]=(native_source_raw,0o600)
    g={"environmentId":ident,"generation":generation,"originJournalSha256":a.sha(journal)}
    source_facts={
      source.IMAGE_IDENTITY:{"configDigest":node_attestation["configDigest"],"manifestDigest":node_attestation["manifestDigest"],
          "sourceRevision":oci_labels["org.opencontainers.image.revision"],"scope":"isolated-test-only"},
      source.RELEASE_PAIR:{"nodeManifest":node_attestation["manifestDigest"],"jvmManifest":attested_roles["jvm"]["manifestDigest"],
          "pairSha256":a.sha(records[build.PAIR][0]),"scope":"isolated-test-only"}}
    records.update({k:(facts.encode(k,g,v),0o600) for k,v in source_facts.items()})
    rr=rollback.verify_role(a.obj(rollback_raw),ident,generation,journal,node["objectId"],attested_roles["rollback"])
    rollback.verify_object(rollback_row,rr,ident)
    g={"environmentId":ident,"generation":generation,"journalSha256":a.sha(journal)}
    rp=a.enc({"kind":"TEST_ORIGIN_ARTIFACT_PROFILE_V1","environment":"test","binding":g,
              "provenance":{"nodeJvm":a.sha(records[build.PAIR][0]),"rollback":a.sha(records[build.ROLLBACK][0])},
              "rollbackRoleSha256":a.sha(rollback_raw),"authority":"test-observation-only"})
    records[rollback.PROFILE]=(rp,0o600)
    rbf={
      rollback.CHECK:{"profileSha256":a.sha(rp),"legacyProfileCompatible":"no"},
      rollback.ROLE:{"objectId":rr["objectId"],"imageDigest":rr["imageDigest"],"startAuthorized":"no"},
      rollback.DEFINITION:{"objectId":rr["objectId"],"definitionSha256":rr["definitionSha256"],"state":"stopped-no-pid"}}
    records.update({k:(facts.encode(k,g,v),0o600) for k,v in rbf.items()})
    records.update(isolation.sudo_record(ident,journal))
    records.update(registration.render(m,ident,journal,opener_unit,generation,opener_record))
    records.update(pending_lifecycle.render(m,ident,journal,generation,opener_record))
    observed={"objectId":row["Id"],"imageDigest":row["Image"][7:],"definitionSha256":docker.definition_digest(row)}
    records.update(entries.derive(m,ident,journal,generation,opener_unit,opener_record,observed,observed["definitionSha256"]))
    p={"environmentId":ident,"generation":generation,"originJournalSha256":a.sha(journal),
       "enrollmentSha256":enrollment,"objectId":attempt["objectId"],"definitionSha256":attempt["definitionSha256"]}
    records[proof.PROOF]=(proof.pending(p),0o600)
    a.need(set(records)==genesis.GENERATED and len(records)==35,
           "test-successor-generated-record-set-divergent")
    return records
