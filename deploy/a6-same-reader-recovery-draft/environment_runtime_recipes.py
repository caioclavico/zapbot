"""Concrete test origin recipes from reviewed policy and signed live Docker data."""
import re

import environment_acceptance as a
import environment_origin_fact_recipes as facts
import environment_test_registration_recipes as registration
import environment_build_role_recipes as build_roles
import environment_native_identity_recipes as native_identity
import environment_rollback_binding_recipes as rollback_binding
import environment_recovery_initial_records as initial_records
import environment_recovery_entry_recipes as recovery_entry
import origin_readback_adapter as readback
import test_opener_contract as opener
import test_build_provenance as provenance
import test_origin_isolation as isolation
import recovery_proof_lifecycle as proof

DEFINITION="guarded/reader-definition-v3.json"
DEFINITION_CODE="guarded/reader_definition_v3.py"
OPENER_UNIT="guarded/odisseu-a6-scope-opener.service"
RUNTIME_RECORDS=frozenset({DEFINITION,OPENER_UNIT,isolation.SUDO_POLICY,proof.PROOF,provenance.RECORD}) | facts.RECORDS | registration.REGISTRATION_RECORDS | build_roles.RECORDS | native_identity.RECORDS | rollback_binding.RECORDS | initial_records.RECORDS | recovery_entry.RECORDS
HEALTH_PIN=re.compile(rb'(?m)^assert hashlib\.sha256\(canonical\(HEALTH\)\)\.hexdigest\(\)==[\x22\x27]([0-9a-f]{64})[\x22\x27]\s*$')


def project_reader_definition(row, sealed_reader):
    # Exact projection of the unchanged guarded consumer, not a reconstruction
    # from a plan or guesses about Docker. Environment values are not written.
    config,host=row["Config"],row["HostConfig"]
    projected={
        "healthcheck":config.get("Healthcheck"),"entrypoint":config.get("Entrypoint"),
        "cmd":config.get("Cmd") or None,"user":config.get("User"),"workdir":config.get("WorkingDir"),
        "mounts":sorted([x["Destination"],x["RW"],x["Type"]] for x in row["Mounts"]),
        "stopTimeout":config.get("StopTimeout"),"labels":sorted(config.get("Labels") or {}),
        "environmentNames":sorted(v.split("=",1)[0] for v in (config.get("Env") or [])),
        "restart":host["RestartPolicy"],"network":host["NetworkMode"],
    }
    import json
    pins=HEALTH_PIN.findall(sealed_reader)
    h=projected["healthcheck"]
    a.need(len(pins)==1 and isinstance(h,dict) and
           a.sha(json.dumps(h,sort_keys=True,separators=(",",":")).encode())==pins[0].decode(),
           "origin-test-reader-health-check-divergent")
    return projected


def render(m,ident,journal,files):
    # This is a second fresh observation against the private signed Node role.
    evidence,row=readback.readback_input(ident,include_docker_row=True)
    a.need(a.enc(evidence[3])==journal and isinstance(row,dict),"origin-test-reader-journal-drift")
    executable,mode=files[DEFINITION_CODE]
    a.need((a.sha(executable),mode)==(m["files"][DEFINITION_CODE]["sha256"],m["files"][DEFINITION_CODE]["mode"]),
           "origin-test-reader-sealed-definition-drift")
    definition=project_reader_definition(row,executable)
    unit,generation,opener_record=opener.load(m,ident,journal)
    attempt=evidence[3]
    proof_context={"environmentId":ident,"generation":generation,
                   "originJournalSha256":a.sha(journal),"enrollmentSha256":m["enrollmentSha256"],
                   "objectId":attempt["objectId"],"definitionSha256":attempt["definitionSha256"]}
    a.need(readback.definition_digest(row)==proof_context["definitionSha256"],
           "origin-test-proof-definition-divergent")
    initial=proof.pending(proof_context)
    proof.check_pending(initial,proof_context,a.sha(initial))
    records=({DEFINITION:(a.enc(definition),0o644),OPENER_UNIT:(unit,0o644),proof.PROOF:(initial,0o600)}
            | isolation.sudo_record(ident,journal) | facts.render(m,ident,journal,generation,evidence,row)
            | provenance.render(m,ident,journal)
            | registration.render(m,ident,journal,unit,generation,opener_record)
            | build_roles.render(m,ident,journal))
    return (records | native_identity.render(m,ident,journal,generation,records)
            | rollback_binding.render(ident,journal,generation,records)
            | initial_records.render(m,ident,journal,generation,opener_record)
            | recovery_entry.render(m,ident,journal,generation,unit,opener_record))
