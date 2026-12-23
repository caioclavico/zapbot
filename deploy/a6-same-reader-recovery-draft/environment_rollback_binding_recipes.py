"""Test OCI/profile and distinct stopped rollback facts; no activation."""
import re

import environment_acceptance as a
import environment_build_role_recipes as build
import environment_origin_fact_recipes as declarative
import origin_readback_adapter as docker

PROFILE="guarded/pinned-profile.json"
CHECK="guarded/profile_check.py"
ROLE="guarded/rollback_role.py"
DEFINITION="guarded/rollback_definition.py"
RECORDS=frozenset({PROFILE,CHECK,ROLE,DEFINITION})
HEX=re.compile(r"[a-f0-9]{64}\Z")
ROLLBACK_NAME="/odisseu-a6-test-origin-rollback"


def verify_role(doc,ident,generation,journal,node,artifact):
    set_expected={"kind","environment","environmentId","generation","journalSha256",
                  "objectId","definitionSha256","imageDigest"}
    a.need(set(doc)==set_expected and doc["kind"]=="TEST_ORIGIN_STOPPED_ROLLBACK_V1" and
           doc["environment"]=="test" and doc["environmentId"]==ident and
           doc["generation"]==generation and doc["journalSha256"]==a.sha(journal) and
           isinstance(doc["objectId"],str) and HEX.fullmatch(doc["objectId"]) and doc["objectId"]!=node and
           isinstance(doc["definitionSha256"],str) and HEX.fullmatch(doc["definitionSha256"]) and
           doc["imageDigest"]==artifact["configDigest"],"test-rollback-role-divergent")
    return doc


def verify_object(row,doc,ident):
    cfg,host,state=row["Config"],row["HostConfig"],row["State"]
    a.need(row["Id"]==doc["objectId"] and row["Name"]==ROLLBACK_NAME and
           row["Image"]==doc["imageDigest"] and
           cfg.get("Labels",{}).get("odisseu.environment.test")==ident and
           cfg.get("User")=="1000:1000" and
           cfg.get("Env",[]).count("RELEASE_ANNOUNCER_ENABLED=false")==1 and
           sum(x.startswith("RELEASE_ANNOUNCER_ENABLED=") for x in cfg.get("Env",[]))==1 and
           host["NetworkMode"]=="none" and not host.get("CapAdd") and not host.get("Privileged") and
           not host.get("PortBindings") and
           not any(m.get("RW") is not False for m in row["Mounts"]) and
           state["Status"] in {"created","exited"} and state["Pid"]==0 and
           docker.definition_digest(row)==doc["definitionSha256"],"test-rollback-live-definition-divergent")
    return row


def render(ident,journal,generation,records):
    raw_pair=records[build.PAIR][0]; raw_rollback=records[build.ROLLBACK][0]
    pair=a.obj(raw_pair); rollback=a.obj(raw_rollback); attempt=a.obj(journal)
    a.need(pair["kind"]=="TEST_LOCAL_RELEASE_PAIR_V1" and rollback["kind"]=="TEST_LOCAL_ROLLBACK_OCI_V1" and
           attempt["environment"]=="test" and attempt["environmentId"]==ident and
           all(x["environment"]=="test" and x["environmentId"]==ident and x["originJournalSha256"]==a.sha(journal)
               for x in (pair,rollback)) and
           rollback["signedRoleStatementSha256"]==pair["signedRoleStatementSha256"],
           "test-rollback-artifact-binding-divergent")
    issuer=a.private(a.AUTH/"issuer.pub",4096)
    trust=a.obj(a.private(a.AUTH/"trust.json"))
    a.need(a.sha(issuer)==trust["issuerPublicSha256"],"test-rollback-role-signer-divergent")
    raw=a.private(a.ROOT/"rollback-role.json",16384)
    a.verify_signature(raw,a.private(a.ROOT/"rollback-role.sig",128),issuer)
    doc=verify_role(a.obj(raw),ident,generation,journal,attempt["objectId"],rollback["artifact"])
    verify_object(docker.inspect_lab_node(doc["objectId"]),doc,ident)
    binding={"environmentId":ident,"generation":generation,"journalSha256":a.sha(journal)}
    profile={"kind":"TEST_ORIGIN_ARTIFACT_PROFILE_V1","environment":"test","binding":binding,
             "provenance":{"nodeJvm":a.sha(raw_pair),"rollback":a.sha(raw_rollback)},
             "rollbackRoleSha256":a.sha(raw),"authority":"test-observation-only"}
    facts={
        CHECK:{"profileSha256":a.sha(a.enc(profile)),"legacyProfileCompatible":"no"},
        ROLE:{"objectId":doc["objectId"],"imageDigest":doc["imageDigest"],"startAuthorized":"no"},
        DEFINITION:{"objectId":doc["objectId"],"definitionSha256":doc["definitionSha256"],"state":"stopped-no-pid"},
    }
    return {PROFILE:(a.enc(profile),0o600)} | {n:(declarative.encode(n,binding,v),0o600) for n,v in facts.items()}
