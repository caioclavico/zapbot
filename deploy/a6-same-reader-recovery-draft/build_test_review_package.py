"""Offline constructor only. It renders bytes to be reviewed, never signs or stages."""
import io
import tarfile

import environment_acceptance as a
import host_genesis_entry as genesis
import origin_readback_adapter as roles
import protected_test_supervisor as supervisor
import protected_test_dispatch_service as dispatch
import test_opener_contract as opener
import test_dispatch_unit_contract as unit


def exact(raw):
    value=a.obj(raw)
    a.need(a.enc(value)==raw,"test-review-noncanonical-record")
    return value


def authentic_export(e, trusted_issuer_sha256, denied_prod_id_sha256):
    a.need(e.keys()=={"enrollment","enrollmentSig","plan","issuerPublic","restoreVerifierPublic",
                      "restoreProof","restoreProofSig","accepted","nodeRole","nodeRoleSig","journal"} and
           all(type(v) is bytes for v in e.values()) and a.sha(e["issuerPublic"])==trusted_issuer_sha256,
           "test-review-export-or-issuer-divergent")
    enrolled=exact(e["enrollment"])
    host=enrolled["host"]
    enrollment_hash=a.sha(e["enrollment"])
    a.verify_signature(e["enrollment"],e["enrollmentSig"],e["issuerPublic"])
    a.check_enrollment(enrolled,host,e["plan"],denied_prod_id_sha256)
    ident=a.sha(a.enc(host))
    proof=exact(e["restoreProof"])
    a.need(proof.keys()=={"lineageSha256","purpose","kind","host","enrollmentSha256","planSha256",
                          "backupId","manifestSha256","seedSha256","sourceFilesystem","restoreFilesystem",
                          "auditImage","auditResult"} and
           proof["kind"]=="TEST_DATOMIC_RESTORE_VERIFIED_V1" and proof["auditResult"]=="DATOMIC_RESTORED_FIXTURE_OK" and
           proof["enrollmentSha256"]==enrollment_hash and
           all(proof[k]==enrolled[k] for k in ("purpose","host","planSha256","backupId","seedSha256",
                                               "sourceFilesystem","restoreFilesystem","auditImage")) and
           all(a.HEX.fullmatch(proof[k]) for k in ("manifestSha256","lineageSha256")) and
           a.sha(e["restoreVerifierPublic"])==enrolled["verifierPublicSha256"],
           "test-review-restore-proof-divergent")
    a.verify_signature(e["restoreProof"],e["restoreProofSig"],e["restoreVerifierPublic"])
    a.need(e["accepted"]==a.enc(proof|{"testVerifierProofSha256":a.sha(e["restoreProof"]),
                                    "acceptance":"TEST_ORIGIN_ACCEPTED_V1"}),"test-review-acceptance-divergent")
    role=exact(e["nodeRole"])
    a.verify_signature(e["nodeRole"],e["nodeRoleSig"],e["issuerPublic"])
    a.need(role.keys()=={"kind","environmentId","enrollmentSha256","acceptedSha256","objectId",
                         "imageDigest","definitionSha256","transaction"} and role["kind"]=="TEST_GENESIS_NODE_ROLE_V1" and
           role["environmentId"]==ident and role["enrollmentSha256"]==enrollment_hash and
           role["acceptedSha256"]==a.sha(e["accepted"]) and roles.TX.fullmatch(role["transaction"]) and
           all(a.HEX.fullmatch(role[k]) for k in ("objectId","imageDigest","definitionSha256")),
           "test-review-role-divergent")
    base={"environment":"test","environmentId":ident}
    plan=base|{"accepted":True,"signedPlanSha256":enrolled["planSha256"]}
    backup=base|{"accepted":True,"restoreIsolated":True,"manifestVerified":True,
                 "manifestSha256":proof["manifestSha256"],"receiptSha256":a.sha(e["accepted"]),
                 "planSha256":a.sha(a.enc(plan))}
    expected=base|{k:role[k] for k in ("transaction","objectId","imageDigest","definitionSha256")}|{
        "requestSha256":a.sha(e["nodeRole"]),"planSha256":backup["planSha256"],"backupSha256":a.sha(a.enc(backup))}
    a.need(e["journal"]==a.enc(expected),"test-review-journal-divergent")
    return ident,enrollment_hash,expected


def inspect_archive(raw,pin,catalog_raw,catalog_pin):
    a.need(a.sha(raw)==pin and a.sha(catalog_raw)==catalog_pin,"test-review-portable-trust-pin-divergent")
    catalog=exact(catalog_raw)
    found={}
    with tarfile.open(fileobj=io.BytesIO(raw),mode="r:") as archive:
        for m in archive:
            a.need(m.isfile() and m.name in catalog and m.name not in found and
                   0<m.size<=8*1024*1024,"test-review-portable-member-divergent")
            payload=archive.extractfile(m).read()
            fact={"sha256":a.sha(payload),"mode":m.mode}
            a.need(fact==catalog[m.name] and m.mode in (0o600,0o644,0o755),
                   "test-review-portable-bytes-or-mode-divergent")
            found[m.name]=payload
    a.need(found.keys()==catalog.keys(),"test-review-portable-member-missing")
    return catalog,found


def build_review(*,export,archive_raw,expected_archive_sha256,code_catalog_raw,expected_code_catalog_sha256,
                 implementation,opener_session,trusted_issuer_sha256,denied_prod_id_sha256,supervisor_unit):
    ident,enrollment,j=authentic_export(export,trusted_issuer_sha256,denied_prod_id_sha256)
    files,payloads=inspect_archive(archive_raw,expected_archive_sha256,code_catalog_raw,expected_code_catalog_sha256)
    a.need(implementation.keys()==supervisor.IMPLEMENTATION and
           all(type(v) is bytes and 0<len(v)<=2*1024*1024 for v in implementation.values()) and
           a.sha(supervisor_unit)==supervisor.SUPERVISOR_SHIPPED_SHA256 and a.HEX.fullmatch(opener_session),
           "test-review-implementation-or-supervisor-divergent")
    disposition=a.obj(implementation["guard-disposition.json"])
    a.need(disposition["schema"]=="ODISSEU_A6_GUARD_DISPOSITION_V1","test-review-guard-disposition-invalid")
    entry=implementation["protected_dispatch_generation_entry.py"]
    a.need(unit.ENTRY not in files,"test-review-archive-entry-collision")
    files[unit.ENTRY]={"sha256":a.sha(entry),"mode":unit.ENTRY_MODE}
    payloads[unit.ENTRY]=entry
    inventory={n:(x["sha256"],x["mode"]) for n,x in files.items()}|{n:None for n in genesis.GENERATED}
    genesis.verify_complete_inventory(inventory,{n:(v,files[n]["mode"]) for n,v in payloads.items()},
                                      disposition["guards"])
    manifest={"kind":"TEST_GENESIS_PORTABLE_REVIEW_V1","environmentId":ident,"enrollmentSha256":enrollment,
              "files":files,"implementation":{n:a.sha(v) for n,v in implementation.items()},
              "guardDisposition":disposition["guards"]}
    journal=export["journal"]
    generation=opener.generation_key(manifest,ident,journal)
    opener_unit=opener.render_unit(generation)
    dispatch_unit=unit.render(generation)
    manifest["units"]={unit.SUPERVISOR:a.sha(supervisor_unit),unit.OPENER:a.sha(opener_unit),unit.NAME:a.sha(dispatch_unit)}
    opener_record={"kind":"TEST_OPENER_CONTRACT_V1","environmentId":ident,"generation":generation,
                   "journalSha256":a.sha(journal),"node":j["objectId"],"session":opener_session,
                   "programSha256":files[opener.EXEC]["sha256"]}
    def member(name):
        return {"name":name,"sha256":manifest["implementation"][name],"environment":"test",
                "environmentId":ident,"generation":generation}
    review={"kind":"TEST_DISPATCH_UNIT_REVIEW_V1","environment":"test","environmentId":ident,
            "enrollmentSha256":enrollment,"generation":generation,"journalSha256":a.sha(journal),
            "session":opener_session,"node":j["objectId"],"definitionSha256":j["definitionSha256"],
            "entry":{"destination":unit.reviewed_destination(generation),"mode":unit.ENTRY_MODE,"sha256":a.sha(entry)},
            "unit":{"destination":unit.UNIT_PATH,"mode":unit.UNIT_MODE,"sha256":a.sha(dispatch_unit)},
            "broker":member(dispatch.BROKER),"observer":member(dispatch.OBSERVER)}
    opener.check(manifest,ident,journal,opener_record,opener_unit)
    unit.check(manifest,ident,journal,opener_record,review,dispatch_unit,broker_name=dispatch.BROKER,
               observer_name=dispatch.OBSERVER)
    auth=dispatch.authority_descriptor(manifest,ident,journal,review)
    records={n:a.enc(record) for n,record in {"portable-review":manifest,"opener-contract":opener_record,
             "dispatcher-review":review,"dispatcher-authority":auth}.items()}
    messages=records|{"dispatcher-authority":dispatch.AUTHORITY_DOMAIN+records["dispatcher-authority"]}
    return {"generation":generation,"records":records,"signatureMessages":messages,
            "units":{"opener.unit":opener_unit,"dispatcher.unit":dispatch_unit},"payloads":payloads}
