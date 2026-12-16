"""Concrete test origin recipes from reviewed policy and signed live Docker data."""
import re

import environment_acceptance as a
import origin_readback_adapter as readback
import test_opener_contract as opener

DEFINITION="guarded/reader-definition-v3.json"
DEFINITION_CODE="guarded/reader_definition_v3.py"
OPENER_UNIT="guarded/odisseu-a6-scope-opener.service"
RUNTIME_RECORDS=frozenset({DEFINITION,OPENER_UNIT})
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
    unit,_,_=opener.load(m,ident,journal)
    return {DEFINITION:(a.enc(definition),0o644),OPENER_UNIT:(unit,0o644)}
