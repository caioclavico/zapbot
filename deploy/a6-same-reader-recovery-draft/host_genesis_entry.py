"""Candidate orchestration for a test-only origin on an empty managed host.

The protected distribution must supply the trusted host backend. There is no
standalone CLI, caller-supplied provider, fallback or production entry point.
"""
import json
import environment_approval as approval
import environment_recipe_admission as recipes
import environment_runtime_recipes as runtime
from environment_origin_contract import BINDING, HEX, TX, digest, require, verify_binding, verify_origin

BASELINE = "guarded/operational-baseline-evidence.json"
ROLE = "guarded/operational-role-candidate.json"
GENERATED = frozenset({BINDING, BASELINE, ROLE}) | approval.APPROVAL_RECORDS | runtime.RUNTIME_RECORDS
EXECUTORS = frozenset({"a6_post_v3_upgrade.py", "a6_production_deploy.py", "a6_supervised_deploy.py"})


def encode(obj):
    return (json.dumps(obj, separators=(",", ":"), sort_keys=True)+"\n").encode()


def token(regex, value):
    return isinstance(value, str) and regex.fullmatch(value) is not None


def verify_complete_inventory(inventory,files,guard_disposition):
    names={n for n in inventory if n.startswith("guarded/")}
    code,records=approval.guarded_partition(guard_disposition,names,GENERATED)
    portable = verify_origin(inventory, GENERATED, files)
    require({n for n in portable if n.startswith("guarded/")}==code and
            EXECUTORS <= portable and
            len(portable & {"launcher", "a6-root-backup"}) == 1,
            "genesis-inventory-divergent")
    return portable


def materialize(backend, inventory, files, guard_disposition):
    """Run under the official backend lock; candidate inputs cannot assert host provenance."""
    verify_complete_inventory(inventory,files,guard_disposition)
    with backend.exclusive_origin_lock():
        host = backend.observe_test_only_empty_host()
        ident = host["environmentId"]
        require(host["environment"] == "test" and token(HEX, ident) and
                host["generationAbsent"] is True and host["enrollmentAbsent"] is True and
                host["systemdPID1"] is True, "genesis-not-empty-test-systemd-host")
        # Official backend must originate and accept these locally, never
        # reinterpret or rewrite copied predecessor records.
        plan, backup, observed, attempt = backend.enroll_and_read_accepted_test_origin(ident)
        require(all(x["environmentId"] == ident and x["environment"] == "test"
                    for x in (plan, backup, observed, attempt)),
                "genesis-origin-environment-divergent")
        require(plan["accepted"] is True and backup["accepted"] is True and
                backup["restoreIsolated"] is True and backup["manifestVerified"] is True and
                backup["planSha256"] == digest(encode(plan)) and
                attempt["planSha256"] == backup["planSha256"] and
                attempt["backupSha256"] == digest(encode(backup)) and
                observed["announcerDisabled"] is True and
                observed["objectId"] == attempt["objectId"] and
                observed["imageDigest"] == attempt["imageDigest"] and
                token(HEX, observed["objectId"]) and token(HEX, observed["imageDigest"]),
                "genesis-official-evidence-divergent")
        tx, request = attempt["transaction"], attempt["requestSha256"]
        require(token(TX, tx) and token(HEX, request), "genesis-attempt-divergent")
        origin = {"environment":"test", "environmentId":ident, "transaction":tx}
        journal = encode(attempt)
        binding = encode(origin | {"requestSha256":request, "attemptSha256":digest(journal)})
        records = {
            BINDING:(binding,0o600),
            BASELINE:(encode(origin | {"journalSha256":digest(journal),
                "planSha256":attempt["planSha256"], "backupSha256":attempt["backupSha256"]}),0o600),
            ROLE:(encode(origin | {"journalSha256":digest(journal),
                "objectId":observed["objectId"],"imageDigest":observed["imageDigest"]}),0o600),
        }
        approval_records=backend.environment_approval_records(ident,journal)
        require(approval_records.keys()==approval.APPROVAL_RECORDS,"genesis-approval-record-set")
        runtime_records=backend.environment_runtime_records(ident,journal,files)
        require(runtime_records.keys()==runtime.RUNTIME_RECORDS,"genesis-runtime-record-set")
        records.update(approval_records)
        records.update(runtime_records)
        sealed = {n:(digest(raw),mode) for n,(raw,mode) in (files|records).items()}
        verify_binding("test",ident,binding,journal,sealed[BINDING][0])
        # Backend owns transactional stage/register/reload and rollback on any exception.
        with backend.stage_generation(ident, files|records, sealed, journal) as stage:
            stage.register_protected_systemd_units()
            require(stage.observe_complete_install() == {"sealed":sealed,
                "environmentId":ident,"supervisorRegistered":True,"openerRegistered":True,"dispatcherRegistered":True,
                "journalSha256":digest(journal)}, "genesis-systemd-full-readback-divergent")
            require(backend.enroll_and_read_accepted_test_origin(ident)==(plan,backup,observed,attempt),
                    "genesis-test-evidence-changed-before-commit")
            require(backend.environment_approval_records(ident,journal)==approval_records,
                    "genesis-test-approval-changed-before-commit")
            require(backend.environment_runtime_records(ident,journal,files)==runtime_records,
                    "genesis-test-runtime-changed-before-commit")
            stage.commit()
        return "genesis-installed"
