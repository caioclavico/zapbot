"""Declarative test counterparts of legacy modules with embedded production pins.

The test supervisor checks these facts against local signed enrollment and fresh
Docker readback. Generated Python files contain constants only: they expose no
legacy plan/start/swap/permit entry points and cannot grant execution.
"""
import ast
import re

import environment_acceptance as a
import origin_readback_adapter as readback

PLAN = "guarded/a6_post_v3_plan.py"
BACKUP = "guarded/a6_post_v3_backup.py"
ENROLLMENT = "guarded/enrollment_profile.py"
NODE_PROBE = "guarded/first_origin_probe.py"
STOPPED_SPEC = "guarded/create_stopped_spec.py"
STAGING = "guarded/inert_staging_boundary.py"
RECORDS = frozenset({PLAN, BACKUP, ENROLLMENT, NODE_PROBE, STOPPED_SPEC, STAGING})
HEX = re.compile(r"[0-9a-f]{64}\Z")


def encode(member, binding, record):
    # JSON restricted to strings (or recursively flat string dicts) then
    # rendered as a Python literal without dynamic code or any imports.
    for value in (binding, record):
        a.need(all(isinstance(k, str) and isinstance(v, str) for k, v in value.items()),
               "test-origin-fact-not-scalar")
    schema = member.rsplit("/", 1)[-1].removesuffix(".py").upper()
    payload = {"kind": "TEST_ORIGIN_" + schema + "_V1", "environment": "test",
               "binding": dict(sorted(binding.items())), "fact": dict(sorted(record.items()))}
    return ("# Generated for the isolated test supervisor; not an authorization.\n"
            "RECORD = " + repr(payload) + "\n").encode("ascii")


def verify(raw, member, binding, fact):
    a.need(member in RECORDS and raw == encode(member, binding, fact),
           "test-origin-generated-fact-divergent")
    parsed = ast.parse(raw.decode("ascii"))
    a.need(len(parsed.body) == 1 and isinstance(parsed.body[0], ast.Assign) and
           len(parsed.body[0].targets) == 1 and
           isinstance(parsed.body[0].targets[0], ast.Name) and parsed.body[0].targets[0].id == "RECORD",
           "test-origin-generated-fact-not-declarative")
    return ast.literal_eval(parsed.body[0].value)


def render(manifest, ident, journal, generation, evidence, row):
    plan, backup, observed, attempt = evidence
    definition = a.sha(a.enc(readback.definition(row)))
    a.need(all(x["environment"] == "test" and x["environmentId"] == ident for x in evidence) and
           all(isinstance(x, str) and HEX.fullmatch(x) for x in
               (ident, generation, manifest["enrollmentSha256"], definition,
                attempt["objectId"], attempt["imageDigest"], plan["signedPlanSha256"],
                backup["receiptSha256"], backup["manifestSha256"])) and
           a.enc(attempt) == journal and a.sha(a.enc(plan)) == attempt["planSha256"] == backup["planSha256"] and
           a.sha(a.enc(backup)) == attempt["backupSha256"] and
           plan["accepted"] is True and backup["accepted"] is True and
           backup["restoreIsolated"] is True and backup["manifestVerified"] is True and
           definition == attempt["definitionSha256"] and
           row["Id"] == observed["objectId"] == attempt["objectId"] and
           row["Image"] == "sha256:" + observed["imageDigest"] == "sha256:" + attempt["imageDigest"] and
           row["State"]["Status"] == "created" and row["State"]["Pid"] == 0 and
           not row["HostConfig"].get("PortBindings") and
           row["HostConfig"].get("Privileged") is not True and
           row["HostConfig"]["NetworkMode"] in {"none", readback.TEST_NETWORK} and
           observed["announcerDisabled"] is True, "test-origin-fact-readback-divergent")
    binding = {"environmentId": ident, "generation": generation,
               "enrollmentSha256": manifest["enrollmentSha256"],
               "journalSha256": a.sha(journal)}
    for fact in ("planSha256", "backupSha256"):
        a.need(HEX.fullmatch(attempt[fact]), "test-origin-fact-readback-divergent")
    facts = {
        PLAN: {"signedPlanSha256": plan["signedPlanSha256"], "acceptedPlanSha256": attempt["planSha256"]},
        BACKUP: {"acceptedBackupSha256": attempt["backupSha256"], "receiptSha256": backup["receiptSha256"],
                 "isolatedRestoreManifestSha256": backup["manifestSha256"]},
        ENROLLMENT: {"planSha256": attempt["planSha256"], "backupReceiptSha256": backup["receiptSha256"]},
        NODE_PROBE: {"objectId": attempt["objectId"], "imageDigest": attempt["imageDigest"],
                     "definitionSha256": definition},
        STOPPED_SPEC: {"objectId": attempt["objectId"], "definitionSha256": definition,
                       "observedState": "created-no-pid", "creationAuthorized": "no"},
        STAGING: {"definitionSha256": definition, "announcer": "disabled", "publicPorts": "none",
                  "networkMode": row["HostConfig"]["NetworkMode"], "privileged": "no"},
    }
    out = {}
    for member, fact in facts.items():
        raw = encode(member, binding, fact)
        verify(raw, member, binding, fact)
        out[member] = (raw, 0o600)
    return out
