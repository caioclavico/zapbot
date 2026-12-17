"""Initial test-only entry contracts. None are an execution registration."""
import environment_acceptance as a
import environment_origin_fact_recipes as facts
import origin_readback_adapter as readback
import same_node_dispatcher as dispatch
import test_opener_contract as opener
import test_dispatch_unit_contract as dispatcher_unit

ACTIVE = "guarded/active_reader_entry.py"
RECONCILE = "guarded/reconciliation_entry_candidate.py"
RESUMABLE = "guarded/successor_executor_resumable.py"
RECORDS = frozenset({ACTIVE, RECONCILE, RESUMABLE})
DISPATCH = "same_node_dispatcher.py"
RUNTIME = "same_node_runtime_binding.py"
SUPERVISOR = "odisseu-a6-test-origin-supervisor.service"
OPENER = "odisseu-a6-test-origin-opener.service"


def hex64(x):
    return isinstance(x, str) and bool(a.HEX.fullmatch(x))


def derive(m, ident, journal, generation, opener_unit, opener_record, observed, definition):
    attempt = a.obj(journal)
    a.need(a.enc(attempt) == journal and attempt.get("environment") == "test"
           and attempt.get("environmentId") == ident and
           all(hex64(x) for x in (ident, generation, m["enrollmentSha256"],
               attempt.get("objectId"), attempt.get("imageDigest"), attempt.get("definitionSha256"),
               definition)) and observed == {"objectId":attempt["objectId"],
               "imageDigest":attempt["imageDigest"],"definitionSha256":definition}
           and definition == attempt["definitionSha256"], "test-entry-node-journal-divergent")
    unit, key = opener.check(m, ident, journal, opener_record, opener_unit)
    d, r = (m["implementation"].get(k) for k in (DISPATCH, RUNTIME))
    a.need(set(m["units"]) == dispatcher_unit.UNITS and all(hex64(x) for x in (
               m["units"][SUPERVISOR], d, r)) and a.sha(unit) == m["units"][OPENER] and
           key == generation, "test-entry-implementation-or-unit-divergent")
    bind = {"environmentId":ident,"generation":generation,"enrollmentSha256":m["enrollmentSha256"],
            "journalSha256":a.sha(journal)}
    same_node = {"objectId":attempt["objectId"],"imageDigest":attempt["imageDigest"],
                 "definitionSha256":definition}
    lane = {"openerUnitSha256":a.sha(unit),"supervisorUnitSha256":m["units"][SUPERVISOR],
            "dispatcherUnitSha256":m["units"][dispatcher_unit.NAME],"dispatcherSha256":d,"runtimeObserverSha256":r}
    data = {
      ACTIVE: same_node | lane | {"openerSession":opener_record["session"],
                                 "readerState":"created-no-pid", "activationAuthorized":"no"},
      RECONCILE: same_node | lane | {"openerSession":opener_record["session"],
                                   "mode":dispatch.MODE,"uncertainAction":"observe-only",
                                   "liveScopeEvidence":"pending","actionAuthorized":"no"},
      RESUMABLE: same_node | lane | {"registrationKind":dispatch.KIND,
                                   "dispatcherSteps":",".join(dispatch.ESTEPS),
                                   "uncertainDispatch":"never-replay",
                                   "newRuntimeAllowed":"no","actionAuthorized":"no"},
    }
    return {n:(facts.encode(n,bind,doc),0o600) for n,doc in data.items()}


def render(m, ident, journal, generation, opener_unit, opener_record):
    evidence, row = readback.readback_input(ident, include_docker_row=True)
    a.need(a.enc(evidence[3]) == journal and row["State"]["Status"] == "created" and
           row["State"]["Pid"] == 0 and row["Image"].startswith("sha256:"),
           "test-entry-origin-not-created")
    definition = readback.definition_digest(row)
    return derive(m, ident, journal, generation, opener_unit, opener_record,
                  {"objectId":row["Id"],"imageDigest":row["Image"][7:],
                   "definitionSha256":definition}, definition)
