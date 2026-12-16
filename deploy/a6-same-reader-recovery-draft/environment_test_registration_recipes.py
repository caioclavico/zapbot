"""Sealed initial test-only bindings for four formerly production-pinned members.

This deliberately records candidate unit bytes, not daemon state or permission
to run a recovery. The protected registrar/dispatcher must establish those
separately; no generated member can run a command.
"""
import re

import environment_acceptance as a
import environment_origin_fact_recipes as declarative
import test_opener_contract as opener
import test_dispatch_unit_contract as dispatcher_unit

ADMISSION = "guarded/first_origin_admission.py"
FACTORY = "guarded/first_origin_runtime_factory.py"
SCOPE = "guarded/first_origin_scope_stage.py"
STAGE = "guarded/stage_active_reader.py"
REGISTRATION_RECORDS = frozenset({ADMISSION, FACTORY, SCOPE, STAGE})
UNIT_KEYS = dispatcher_unit.UNITS
HEX = re.compile(r"[0-9a-f]{64}\Z")


def render(m, ident, journal, expected_unit, generation, opener_record):
    attempt = a.obj(journal)
    a.need(attempt["environment"] == "test" and attempt["environmentId"] == ident and
           isinstance(m["units"], dict) and set(m["units"]) == UNIT_KEYS and
           all(isinstance(v, str) and HEX.fullmatch(v) for v in m["units"].values()) and
           opener_record["environmentId"] == ident and opener_record["journalSha256"] == a.sha(journal) and
           opener_record["node"] == attempt["objectId"], "test-origin-registered-scope-divergent")
    canonical, key = opener.check(m, ident, journal, opener_record, expected_unit)
    a.need(key == generation and canonical == expected_unit and a.sha(canonical) ==
           m["units"]["odisseu-a6-test-origin-opener.service"], "test-origin-registered-unit-divergent")
    bind = {"environmentId": ident, "generation": generation, "journalSha256": a.sha(journal),
            "enrollmentSha256": m["enrollmentSha256"]}
    plan = {"observedObjectId": attempt["objectId"], "observedDefinitionSha256": attempt["definitionSha256"]}
    fact = {
      ADMISSION: plan | {"acceptedPlanSha256": attempt["planSha256"], "acceptedBackupSha256": attempt["backupSha256"],
                         "authority": "test-origin-only", "actionAuthorized": "no"},
      FACTORY: plan | {"supervisorUnitSha256": m["units"]["odisseu-a6-test-origin-supervisor.service"],
                       "dispatcherUnitSha256":m["units"][dispatcher_unit.NAME],
                       "openerUnitSha256": a.sha(canonical), "unitState": "reviewed-not-observed"},
      SCOPE: plan | {"plannedOpenerSession": opener_record["session"],
                     "openerUnitSha256": a.sha(canonical), "scopeObservation": "pending"},
      STAGE: plan | {"role": "same-node", "candidateLifecycle": "registration-only",
                     "newObjectAuthorized": "no", "restartAuthorized": "no"},
    }
    return {n: (declarative.encode(n, bind, data), 0o600) for n, data in fact.items()}
