"""Render only test-local records from authenticated enrollment and known OCI metadata."""
import secrets

import environment_acceptance as a
import environment_approval as panel
import environment_native_identity_recipes as source
import environment_build_role_recipes as roles
import environment_rollback_binding_recipes as rollback
import build_test_review_package as review


def panel_record(ident,enrollment,journal):
    raw=a.enc({"kind":"TEST_PANEL_APPROVAL_V1","environment":"test","environmentId":ident,
               "enrollmentSha256":enrollment,"journalSha256":a.sha(journal),
               "approvalReference":"test-approval-"+secrets.token_hex(32),
               "textSha256":a.sha(panel.SYNTHETIC_TEXT),"announcementEnabled":False})
    panel.require_valid_panel(enrollment,ident,journal,raw)
    return raw


def native_source_record(ident,enrollment,journal,config_raw,manifest_raw,dockerfile_raw,prior_attestation):
    j=review.exact(journal)
    a.need(j["environment"]=="test" and j["environmentId"]==ident and
           a.sha(config_raw)==j["imageDigest"] and
           prior_attestation["configDigest"]=="sha256:"+j["imageDigest"] and
           prior_attestation["manifestDigest"]=="sha256:"+a.sha(manifest_raw),
           "test-record-native-previous-attestation-divergent")
    manifest=a.obj(manifest_raw)
    labels=a.obj(config_raw)["config"]["Labels"]
    a.need(manifest["config"]["digest"]==prior_attestation["configDigest"] and
           [x["digest"] for x in manifest["layers"]]==prior_attestation["layerDigests"] and
           labels.get("io.odisseu.test.wa-linked-v1")=="required",
           "test-record-native-role-manifest-divergent")
    raw=a.enc({"kind":"TEST_NODE_NATIVE_SOURCE_V1","environment":"test","environmentId":ident,
               "enrollmentSha256":enrollment,"originJournalSha256":a.sha(journal),
               "sourceRevision":labels["org.opencontainers.image.revision"],
               "patchedSourceSha256":labels["io.odisseu.test.patch-sha256"],
               "dockerfileSha256":a.sha(dockerfile_raw),"artifactManifest":prior_attestation["manifestDigest"]})
    source.check_source(raw,ident,enrollment,journal,prior_attestation["manifestDigest"],labels)
    return raw


def build_roles_record(ident,enrollment,journal,attested_roles):
    j=review.exact(journal)
    a.need(j["environment"]=="test" and j["environmentId"]==ident and set(attested_roles)==set(roles.ROLES),
           "test-record-all-independent-oci-roles-required")
    pins={k:{x:v[x] for x in roles.PINS} for k,v in attested_roles.items()}
    record={"kind":"TEST_ORIGIN_OCI_ROLES_V1","environment":"test","environmentId":ident,
            "enrollmentSha256":enrollment,"originJournalSha256":a.sha(journal),"roles":pins}
    roles.check_statement(record,ident,enrollment,journal,"sha256:"+j["imageDigest"])
    return a.enc(record)


def rollback_record(ident,journal,generation,attested_rollback,stopped_snapshot):
    # A live canonical definition readback is mandatory. Never construct a
    # rollback enrollment by copying the candidate Node or a Docker tag.
    import origin_readback_adapter as native
    j=review.exact(journal)
    a.need(j["environment"]=="test" and j["environmentId"]==ident,
           "test-record-rollback-journal-divergent")
    record={"kind":"TEST_ORIGIN_STOPPED_ROLLBACK_V1","environment":"test","environmentId":ident,
            "generation":generation,"journalSha256":a.sha(journal),
            "objectId":stopped_snapshot["Id"],"imageDigest":attested_rollback["configDigest"],
            "definitionSha256":native.definition_digest(stopped_snapshot)}
    rollback.verify_role(record,ident,generation,journal,j["objectId"],attested_rollback)
    rollback.verify_object(stopped_snapshot,record,ident)
    return a.enc(record)
