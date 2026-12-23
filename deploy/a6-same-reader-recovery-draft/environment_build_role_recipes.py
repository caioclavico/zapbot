"""Local test build roles verified against signed intent and actual OCI bytes."""
import re

import environment_acceptance as a
import origin_readback_adapter as r
import test_build_provenance as o

PAIR = "guarded/canonical-master-artifacts.json"
ROLLBACK = "guarded/authenticated-rollback-provenance.json"
NATIVE = "guarded/native-source-contract.json"
RECORDS = frozenset({PAIR, ROLLBACK})
ROLES = ("node", "jvm", "rollback")
PINS = {"configDigest", "manifestDigest", "indexSha256"}
DIGEST = re.compile(r"sha256:[a-f0-9]{64}\Z")


def _digest(x, prefixed=False):
    return isinstance(x, str) and bool((DIGEST if prefixed else a.HEX).fullmatch(x))


def check_statement(doc, ident, enrollment, journal, node):
    a.need(type(doc) is dict and set(doc) == {"kind","environment","environmentId",
           "enrollmentSha256","originJournalSha256","roles"} and
           doc["kind"] == "TEST_ORIGIN_OCI_ROLES_V1" and doc["environment"] == "test" and
           (doc["environmentId"], doc["enrollmentSha256"], doc["originJournalSha256"]) ==
           (ident, enrollment, a.sha(journal)), "test-build-role-context-divergent")
    pins = doc["roles"]
    a.need(type(pins) is dict and set(pins) == set(ROLES), "test-build-role-set-divergent")
    for p in pins.values():
        a.need(type(p) is dict and set(p) == PINS and _digest(p["configDigest"], True)
               and _digest(p["manifestDigest"], True) and _digest(p["indexSha256"]),
               "test-build-role-pin-invalid")
    for k in PINS:
        a.need(len({p[k] for p in pins.values()}) == len(ROLES), "test-build-role-alias")
    a.need(pins["node"]["configDigest"] == node, "test-build-enrolled-node-divergent")
    return pins


def render(m, ident, journal):
    _, _, host, enrollment, _, _ = r.accepted_input()
    a.need(a.sha(a.enc(host)) == ident and m["enrollmentSha256"] == enrollment,
           "test-build-enrollment-divergent")
    evidence, observed = r.readback_input(ident, include_docker_row=True)
    attempt = evidence[3]
    a.need(a.enc(attempt) == journal and attempt["environment"] == "test"
           and attempt["environmentId"] == ident, "test-build-journal-divergent")
    trust = a.obj(a.private(a.AUTH / "trust.json"))
    issuer = a.private(a.AUTH / "issuer.pub", 4096)
    a.need(a.sha(issuer) == trust["issuerPublicSha256"], "test-build-issuer-divergent")
    raw = a.private(a.ROOT / "oci-build-roles.json")
    a.verify_signature(raw, a.private(a.ROOT / "oci-build-roles.sig", 128), issuer)
    pins = check_statement(a.obj(raw), ident, enrollment, journal, observed["Image"])
    actual = {}
    for role in ROLES:
        fact = o.measure(a.ROOT / (role + "-oci"), pins[role]["configDigest"][7:])
        a.need(all(fact[k] == pins[role][k] for k in PINS), "test-build-oci-pin-divergent")
        actual[role] = fact
    again, current = r.readback_input(ident, include_docker_row=True)
    a.need(again == evidence and current["Image"] == observed["Image"] and
           a.private(a.ROOT / "oci-build-roles.json") == raw,
           "test-build-live-evidence-drift")
    common = {"environment":"test", "environmentId":ident, "enrollmentSha256":enrollment,
              "originJournalSha256":a.sha(journal), "signedRoleStatementSha256":a.sha(raw)}
    return {
        PAIR:(a.enc(common | {"kind":"TEST_LOCAL_RELEASE_PAIR_V1",
                    "artifacts":{k:actual[k] for k in ("node","jvm")}}),0o600),
        ROLLBACK:(a.enc(common | {"kind":"TEST_LOCAL_ROLLBACK_OCI_V1",
                        "role":"rollback","artifact":actual["rollback"]}),0o600),
    }
