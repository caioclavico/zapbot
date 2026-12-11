"""Node-only transition orchestration. No CLI, queue, or general-deploy entry."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import runpy
import time

import a6_node_operational_registry as registry
from a6_node_transition_artifact import OVERLAY, ZIP_SHA256, verify as verify_zip
from a6_node_transition_registrar import checksum, need, validate_snapshot

TARGET = "8be1b9198ac22fa5c7f578a322c5ac00e2b93cb4"
IMAGES = {
    "node": "sha256:fcfd94447f1e15975cae037e02a0fe1d04a184452372eb24c045bac1d68ee722",
    "jvm": "sha256:8863b4fa2abdfcefed02074f58fb854007177efc44456a5403718d1a0b9687b3",
}
CHANGES = {
    "scripts/lib/a6-link-announcement-scope.cjs":
        "a7aa297883bee20a05d834ee23363ef1e37eee641eb11da62e5dd80bcdd8148e",
    "src/zapbot/core.cljs":
        "813d0f28bf115dfdf0069d086b1ffd107335dad3d4afd676d8757f82930a4b3f",
}
BUILD = "sha256:076049cafe05d4f9e9eec53a49b7c41243367e7843671a3e5f04e9e97a51a7dd"
ATTEMPTS = Path("/etc/odisseu-a6/node-only-attempts")
JOURNAL = Path("/home/caioclavico/.odisseu-a6-window/a6-window-checkpoint.json")


def _docker_read(args):
    # Deliberately exclude load, run, create, exec, stop, start and rename.
    allowed = args[0] in {"docker", "/usr/bin/docker"} and (
        args[1:] == ["info"] or args[1:2] in (["inspect"], ["ps"])
        or args[1:3] == ["image", "inspect"])
    need(allowed, "node-transition-unexpected-observation-command")
    return subprocess.run(["/usr/bin/docker", *args[1:]], capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, timeout=12, check=False)


def _same_datomic_holders():
    result = _docker_read(["docker", "ps", "-a", "--filter",
        "volume=odisseu-a6-cutover-datomic", "--format", "{{.Names}}\t{{.State}}"])
    rows = result.stdout.splitlines()
    return (result.returncode == 0 and len(rows) == 2
            and "odisseu-a6-jvm\trunning" in rows
            and any("odisseu-a6-jvm-previous\t" + s in rows
                    for s in ("exited", "created", "dead")))


def _source_preflight(before, held):
    from a6_link_preflight import link_preflight
    fd = os.open(JOURNAL, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(f.fileno())
        need(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and not info.st_mode & 0o022
             and 0 < info.st_size <= 4 * 1024 * 1024, "node-transition-journal-untrusted")
        raw = f.read(info.st_size + 1)
    need(len(raw) == info.st_size and hashlib.sha256(raw).hexdigest() == before["checkpointHash"],
         "node-transition-journal-drift")
    return link_preflight(_docker_read, ["/usr/bin/docker"], json.loads(raw),
                          lock_verified=held(), hold_value="true" if before["hold"] is True else None)


def _images():
    from a6_auto_deploy import prepare_official_images
    return prepare_official_images({"sha":TARGET, **{s+"Digest": d for s,d in IMAGES.items()}}, _docker_read)


def _backup(window):
    from a6_link_canonical_host import canonical_backup_readback
    return canonical_backup_readback(window)


def _artifact(evidence):
    need(type(evidence) is dict and evidence.get("overlayRevision") == OVERLAY
         and evidence.get("archiveSha256") == ZIP_SHA256 and evidence.get("imageId") == BUILD
         and evidence.get("changes") == CHANGES, "node-transition-build-pin-mismatch")


def preflight(*, before, report, backup, official_images, evidence, held):
    """The only gate before import on the existing operational path."""
    return _preflight(before=before, report=report, backup=backup,
                      official_images=official_images, evidence=evidence, held=held,
                      candidate_sha=TARGET, candidate_digests=IMAGES)


def _preflight(*, before, report, backup, official_images, evidence, held,
               candidate_sha, candidate_digests, verify_artifact=_artifact):
    """Shared origin checks; revision-specific callers pin candidate identity."""
    from a6_post_v3_backup import digest
    validate_snapshot(before)
    verify_artifact(evidence)
    need(held() is True, "node-transition-lock-unverified")
    need(type(report) is dict and report.get("state") == "baseline-verified"
         and report.get("scope") == "preparation-only" and report.get("deployStarted") is False
         and report.get("blocked") == [], "node-transition-official-preflight-refused")
    preserved = report.get("rollback_preserved")
    need(type(preserved) is dict and set(preserved) == {"node","jvm"}
        and all(type(preserved[s]) is dict
            and preserved[s].get("container") == before[k]["id"]
            and preserved[s].get("image") == before[k]["image"]
            for s,k in (("node","rollbackNode"),("jvm","rollbackJvm"))),
        "node-transition-rollback-not-verified")
    need(official_images is True, "node-transition-candidate-images-unverified")
    need(type(backup) is dict and backup.get("operation") == "post-v3-preflight"
         and type(backup.get("capacity")) is dict and backup["capacity"].get("sufficient") is True
         and type(backup.get("plan")) is dict, "node-transition-backup-unverified")
    plan = backup["plan"]
    need(backup.get("planSha256") == digest(plan) and plan.get("windowId") == before["sourceWindow"]
         and plan.get("imageSha") == before["node"]["revision"] == before["jvm"]["revision"]
         and all(plan.get(s+"Digest") == before[s]["image"] for s in ("node", "jvm"))
         and all(plan.get(k+"Digest") == before[k]["image"] for k in ("rollbackNode","rollbackJvm")),
         "node-transition-backup-drift")
    return {"sourceWindow":before["sourceWindow"],"sourcePlanHash":before["sourcePlanHash"],
            "checkpointHash":before["checkpointHash"],"originHash":checksum(before),
            "candidateSha":candidate_sha,"candidateDigests":dict(candidate_digests),
            "buildHash":checksum(evidence)}


def _authorized(before, evidence, authorization, signature, verify, clock):
    need(type(authorization) is dict and type(signature) is bytes and len(signature) == 64,
         "node-transition-operator-authorization-required")
    need(authorization.get("purpose") == registry.AUTH, "node-transition-authorization-mismatch")
    expected = registry.authorization_fields(before=before, artifact=evidence,
        transaction=authorization.get("transaction"), issued_at=authorization.get("issuedAt"),
        expires_at=authorization.get("expiresAt"))
    need(authorization == expected, "node-transition-operator-authorization-mismatch")
    now = clock()
    need(type(now) is int and expected["issuedAt"] <= now < expected["expiresAt"],
         "node-transition-authorization-expired")
    need(verify(registry._bytes(expected),signature) is True, "node-transition-operator-signature-invalid")


def _registration(*, before, observed, evidence, authorization, signature, verify, clock, held):
    need(held() is True, "node-transition-lock-unverified")
    return registry.verify_observed_registration(before=before, observed=observed, artifact=evidence,
        authorization=authorization, signature=signature, verify_operator_signature=verify, clock=clock)


def _survey(*, read, official, backup, images, evidence, held):
    before = deepcopy(read())
    gate = preflight(before=before, report=official(before, held),
                     backup=backup(before["sourceWindow"]), official_images=images(),
                     evidence=evidence, held=held)
    need(held() is True and read() == before, "node-transition-origin-drift")
    return before, gate


def _transition(*, before, gate, evidence, authorization, signature, verify, clock,
                held, read, holders, driver, reserve, persist):
    _authorized(before,evidence,authorization,signature,verify,clock)
    need(driver.check_origin(deepcopy(before)) is True,"node-transition-driver-preflight-refused")
    need(held() is True,"node-transition-execution-lock-drift")
    need(read() == before,"node-transition-execution-origin-drift")
    reserve(authorization, gate)
    _authorized(before,evidence,authorization,signature,verify,clock)
    need(driver.import_node(BUILD) == BUILD, "node-transition-imported-id-mismatch")
    need(held() is True and read() == before, "node-transition-origin-drift")
    _authorized(before,evidence,authorization,signature,verify,clock)
    driver.replace_node(before["node"]["id"], BUILD, deepcopy(registry.SCOPE_MOUNTS))
    observed = read()
    record = _registration(before=before,observed=observed,evidence=evidence,authorization=authorization,
                           signature=signature,verify=verify,clock=clock,held=held)
    need(holders() is True,"node-transition-postcheck-datomic-holder-drift")
    need(held() is True,"node-transition-postcheck-lock-drift")
    need(read() == observed,"node-transition-postcheck-inventory-drift")
    _authorized(before,evidence,authorization,signature,verify,clock)
    return persist(record)


def rehearse(*, read, official, backup, images, verify_artifact, model, operator_fixture,
             clock, lock, holders):
    """Same orchestration as execution, but an internal memory-only driver and registrar."""
    with lock() as held:
        evidence = deepcopy(verify_artifact())
        before, gate = _survey(read=read, official=official, backup=backup,
                               images=images, evidence=evidence, held=held)
        auth, sig, verify = operator_fixture(deepcopy(before), deepcopy(evidence))
        trial = None

        class MemoryDriver:
            def check_origin(self, snapshot):
                return snapshot == before

            def import_node(self, image_id):
                return evidence["imageId"] if image_id == BUILD else None

            def replace_node(self, old_id, image_id, mounts):
                nonlocal trial
                need(old_id == before["node"]["id"] and image_id == BUILD
                     and mounts == registry.SCOPE_MOUNTS, "node-transition-model-parameters")
                trial = deepcopy(model(deepcopy(before), deepcopy(evidence)))
                validate_snapshot(trial)

        def commit(record):
            need(held() is True and read() == before, "node-transition-origin-drift")
            fields = record["authorization"]
            return {"mode":"rehearsal","acceptedForDeploy":False,"productionChanged":False,
                    **{k: fields[k] for k in ("sourceWindow","nodeImageSha","nodeDigest",
                                               "jvmImageSha","jvmDigest")}}

        return _transition(before=before,gate=gate,evidence=evidence,authorization=auth,
            signature=sig,verify=verify,clock=clock,held=held,
            read=lambda: read() if trial is None else deepcopy(trial),
            holders=holders,driver=MemoryDriver(),reserve=lambda *_: None,persist=commit)


def rehearse_on_host(*, verify_artifact, model, operator_fixture, clock):
    return rehearse(read=registry.read_live_snapshot, official=_source_preflight, backup=_backup,
                    images=_images, verify_artifact=verify_artifact, model=model,
                    operator_fixture=operator_fixture, clock=clock, lock=registry.official_node_lock,
                    holders=_same_datomic_holders)


def execute_on_host(*, archive, authorization, signature):
    """Future root-only entry, with fixed host sources and the narrow Docker driver.

    This entry is not called by a CLI, systemd unit, web route, or rehearsal.
    The private root-managed build-only archive and operator enrollment are
    prerequisites. No part of the entry point enables a deployment or linkage.
    """
    from a6_node_only_docker import NodeDockerDriver
    need(os.geteuid() == 0, "node-transition-root-required")
    archive = registry._trusted(archive,0o400,stat.S_ISREG)
    attempts = registry._trusted(ATTEMPTS,0o700,stat.S_ISDIR)
    target = registry._trusted(registry.ROOT,0o700,stat.S_ISDIR)
    engine_path = registry._trusted(Path(__file__).resolve().with_name("deploy-service.py"),
                                   0o755,stat.S_ISREG)
    need(attempts != target, "node-transition-storage-collision")
    verify = registry.operator_signature
    read = registry.read_live_snapshot
    def clock():
        return int(time.time())
    with registry.official_node_lock() as held:
        evidence = verify_zip(archive,expected_changes=CHANGES)
        before, gate = _survey(read=read, official=_source_preflight,
                              backup=_backup,images=_images,evidence=evidence,held=held)
        _authorized(before,evidence,authorization,signature,verify,clock)

        def guard():
            need(held() is True and read() == before and _same_datomic_holders(),
                 "node-transition-origin-drift")
            _authorized(before,evidence,authorization,signature,verify,clock)

        engine = runpy.run_path(str(engine_path))["Engine"]()
        docker = NodeDockerDriver(engine,transaction=authorization["transaction"],assert_authorized=guard)

        class EnrolledDriver:
            def check_origin(self, snapshot):
                return docker.check_origin(snapshot)

            def import_node(self, image_id):
                return docker.import_node(archive, image_id)

            def replace_node(self, old_id, image_id, mounts):
                docker.replace_node(old_id, image_id, mounts)

        def reserve(auth, observed_gate):
            name = auth["transaction"] + ".json"
            need(not os.path.lexists(target/name), "node-transition-authorization-already-used")
            # Durable, append-once; failures never retry or roll back automatically.
            registry._put_new(attempts,{"authorization":auth,"preflightHash":checksum(observed_gate)})

        return _transition(before=before,gate=gate,evidence=evidence,authorization=authorization,
            signature=signature,verify=verify,clock=clock,held=held,read=read,
            holders=_same_datomic_holders,driver=EnrolledDriver(),reserve=reserve,
            persist=lambda record: registry._put_new(target,record))
