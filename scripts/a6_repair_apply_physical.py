"""One fresh same-VM recovery point for the exact incident repair apply.

This module admits only the separately authorized repair-apply coordinator's
root claim. It neither applies a repair nor produces any release authority.
No CLI, source override, off-host copy or generic deployment backup format.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import os
from pathlib import Path
import re
import shutil
from types import SimpleNamespace

import a6_repair_physical as prior_physical
from a6_repair_physical import (_tree, _manifest_bytes, _copy, _write_manifest,
                                _read_manifest, _observed, _need)
from a6_production_backup import _dir_bytes, admit
from a6_production_contract import DATOMIC_SOURCE, VM
from a6_production_deploy import shutdown_witness
from a6_rollback_replacement import Book
from a6_snapshot_backup import digest, _time
from a6_window_journal import _contains_secret_material

ROOT_UID = 0
REPAIR_ROOT = Path("/var/backups/odisseu-a6-repair-apply")
BASELINE = "8eac0e3e7df8bfd2740476447f96e44590d13b8811b132195b3ab6a656947ef6"
PRIOR_PHYSICAL = "64bb0a88d6d982085705f2e12f2ea88589cbc588fd7809c3d215e90980985afc"
INSPECTION = "66e69a2ad0bf73c77bac38b74305e64046bea938cfe5d45d42e87f23175c00d3"
ORIGINAL_PLAN = "0cc415869a24b882e3441b12a87ae14b677da47f1657061e79b44831ab125a88"
COMPLETED = "gha-51556629491"
PRIOR = "repair-0241-20261224-01"
INTENT_KIND = "a6-repair-apply-only-v1"
RESULT_KIND = "a6-repair-apply-physical-result-v1"
INTENT = "repair-apply-intent.json"
CLAIM = "repair-seq12-claim.json"
STARTED = "repair-apply-physical-started.json"
RESULT = "repair-apply-physical-result.json"
MANIFEST = "repair-apply-physical-manifest.txt"
AUTHORITY = dict(snapshotAuthority=False, rollbackAuthority=False,
                 repairAuthority=False, releaseAuthority=False)
HEX = re.compile(r"[0-9a-f]{64}\Z")
WINDOW = re.compile(r"repair-apply-0241-[a-z0-9][a-z0-9-]{0,44}\Z")


def _prior_evidence(*, verify_copies):
    """Never consult the live volume or mutate any prior artifact."""
    dest = prior_physical.REPAIR_ROOT / PRIOR
    Book(prior_physical.REPAIR_ROOT, owner=ROOT_UID)
    book = Book(dest, owner=ROOT_UID)
    old_intent = book.read(prior_physical.INTENT)
    old_started = book.read(prior_physical.STARTED)
    old_result = book.read(prior_physical.RESULT)
    inspection_claim = book.read("repair-inspection-claim.json")
    inspection = book.read("repair-inspection-result.json")
    # These are exact incident pins, not caller-declared evidence. The old
    # private receipt and inspector aggregate both explicitly have no authority.
    _need(type(old_intent) is dict and type(old_started) is dict and type(old_result) is dict
          and digest(old_result) == PRIOR_PHYSICAL and old_result["window"] == PRIOR
          and old_result.get("physicalManifestVerified") is True
          and old_result.get("sourcePreserved") is True and old_result.get("restoreIsolated") is True
          and all(old_result.get(k) is False for k in AUTHORITY)
          and type(inspection) is dict and digest(inspection) == INSPECTION
          and inspection.get("baselineSequence") == 12 and inspection.get("baselineSha256") == BASELINE
          and inspection.get("physicalReceiptSha256") == PRIOR_PHYSICAL
          and type(inspection_claim) is dict and digest(inspection_claim) == inspection.get("claimSha256")
          and inspection.get("aggregate") == {"status":"MIRROR_ONLY_CANDIDATE", "blocked":1,
             "reason":"partial-v3-progress", "planSha256":ORIGINAL_PLAN}
          and all(inspection.get(k) is False and inspection_claim.get(k) is False for k in AUTHORITY),
          "repair_apply_prior_proof_unbound")
    prior_physical._book(dest,old_intent)
    _need(old_started.get("intentSha256") == digest(old_intent)
          and old_result["journalSha256"] == old_started.get("journalSha256") == digest(old_started["journal"])
          and old_result["exitSha256"] == old_started.get("exitSha256") == digest(old_started["exit"]),
          "repair_apply_prior_proof_unbound")
    if verify_copies:
        _need(prior_physical.verify_physical_receipt(dest,old_intent,
              old_result["journalSha256"],old_result["exitSha256"]) == old_result,
              "repair_apply_prior_proof_unbound")
    return (digest(old_intent), digest(old_started), digest(old_result),
            digest(inspection_claim), digest(inspection))


def _book(destination, intent):
    destination = Path(destination)
    _need(os.geteuid() == ROOT_UID and destination.parent == REPAIR_ROOT
          and WINDOW.fullmatch(destination.name), "repair_physical_scope_invalid")
    root = Book(REPAIR_ROOT, owner=ROOT_UID)
    book = Book(destination, owner=ROOT_UID)
    expected = dict(kind=INTENT_KIND, window=destination.name, baselineSequence=12,
                    baselineSha256=BASELINE, completedWindow=COMPLETED,
                    priorWindow=PRIOR, priorPhysicalReceiptSha256=PRIOR_PHYSICAL,
                    inspectionReceiptSha256=INSPECTION, originalPlanSha256=ORIGINAL_PLAN, **AUTHORITY)
    from a6_operational_baseline import (REPAIR_APPLY_NEXT_WINDOW,REPAIR_APPLY_NEXT_BASELINE_SHA256,
        REPAIR_APPLY_NEXT_CLAIM,REPAIR_APPLY_NEXT_INTENT_KIND,REPAIR_APPLY_NEXT_ORIGIN_SHA256,
        REPAIR_APPLY_NEXT_PREPARE_RECORD,REPAIR_APPLY_NEXT_PREPARE_CLAIM,_repair_apply_next_evidence_pins)
    singleton=CLAIM
    fields = set(expected) | {"liveContainers", "checkpointSha256", "generation", "startedAt", "previousJvm", "originSha256"}
    if destination.name==REPAIR_APPLY_NEXT_WINDOW:
        singleton=REPAIR_APPLY_NEXT_CLAIM
        expected.update(kind=REPAIR_APPLY_NEXT_INTENT_KIND,baselineSequence=13,baselineSha256=REPAIR_APPLY_NEXT_BASELINE_SHA256,
                        originSha256=REPAIR_APPLY_NEXT_ORIGIN_SHA256,**_repair_apply_next_evidence_pins())
        fields=set(expected)|{"liveContainers","checkpointSha256","generation","startedAt","previousJvm","preparationSha256"}
        prep=book.read(REPAIR_APPLY_NEXT_PREPARE_RECORD)
        _need(type(prep) is dict and prep=={"kind":"a6-repair-apply-next-preparation-v1","window":destination.name,
              "baselineSequence":13,"baselineSha256":REPAIR_APPLY_NEXT_BASELINE_SHA256,"generation":intent.get("generation"),
              **_repair_apply_next_evidence_pins(),**AUTHORITY}
              and digest(prep)==intent.get("preparationSha256")
              and root.read(REPAIR_APPLY_NEXT_PREPARE_CLAIM)=={"window":destination.name,"claimSha256":digest(prep)},
              "repair_physical_next_preparation_unbound")
    _need(type(intent) is dict and set(intent) == fields
          and all(intent.get(k) == v and type(intent[k]) is type(v) for k, v in expected.items())
          and type(intent["liveContainers"]) is dict and set(intent["liveContainers"]) == {"jvm", "node"}
          and all(isinstance(v, str) and HEX.fullmatch(v) for v in intent["liveContainers"].values())
          and intent["liveContainers"]["jvm"] != intent["liveContainers"]["node"]
          and type(intent["previousJvm"]) is dict
          and set(intent["previousJvm"]) == {"containerId", "imageDigest", "fingerprint"}
          and all(type(intent["previousJvm"][k]) is str and HEX.fullmatch(intent["previousJvm"][k])
                  for k in ("containerId","fingerprint"))
          and intent["previousJvm"]["containerId"] not in intent["liveContainers"].values()
          and type(intent["previousJvm"]["imageDigest"]) is str
          and re.fullmatch(r"sha256:[0-9a-f]{64}",intent["previousJvm"]["imageDigest"])
          and all(isinstance(intent[k], str) and HEX.fullmatch(intent[k])
                  for k in ("checkpointSha256", "generation", "originSha256"))
          and book.read(INTENT) == intent
          and root.read(singleton)=={"window":destination.name,"intentSha256":digest(intent)},
          "repair_physical_intent_unbound")
    _time(intent["startedAt"])
    return root, book


def _check_quiescence(intent, quiescence):
    from a6_operational_baseline import REPAIR_APPLY_NEXT_WINDOW,REPAIR_APPLY_NEXT_INTENT_KIND,REPAIR_APPLY_NEXT_JOURNAL_PROTOCOL
    protocol=REPAIR_APPLY_NEXT_JOURNAL_PROTOCOL if intent.get("window")==REPAIR_APPLY_NEXT_WINDOW and intent.get("kind")==REPAIR_APPLY_NEXT_INTENT_KIND else "REPAIR_APPLY_PHYSICAL_ONLY_V1"
    journal, stopped = quiescence()
    events = journal.data.get("events")
    _need(journal.data.get("windowId") == intent["window"]
          and journal.data.get("pending") is None and journal.data.get("holdReleased") is False
          and journal.data.get("deployComplete") is False
          and journal.data.get("datomicRestored") is False
          and journal.data.get("phaseHistory") == ["PREPARATION"] and journal.data.get("steps") == []
          and journal.data.get("binding") == {"vmHostname":VM["hostname"], "imageSha":None,
              "jvmDigest":None, "nodeDigest":None, "destination":intent["window"],
              "v3Protocol":protocol}
          and type(events) is list and [e.get("kind") for e in events] ==
          ["repair_apply_attempt_opened", "repair_apply_node_maintenance_requested", "repair_apply_node_quiescent", "intent", "done"]
          and all(e.get("op") == "repair-apply-jvm-exit" for e in events[-2:])
          and stopped["containerId"] == intent["liveContainers"]["jvm"]
          and _time(stopped["finishedAt"]) >= _time(intent["startedAt"])
          and shutdown_witness(journal, stopped, "jvm"),
          "repair_physical_quiescence_unverified")
    _need(type(journal.data) is dict and type(stopped) is dict
          and set(stopped) == {"containerId", "startedAt", "finishedAt", "restartCount", "running", "pid", "exitCode"}
          and stopped["running"] is False and type(stopped["pid"]) is int and stopped["pid"] == 0
          and type(stopped["restartCount"]) is int and stopped["restartCount"] >= 0
          and type(stopped["exitCode"]) is int and stopped["exitCode"] in (0, 143)
          and _time(stopped["finishedAt"]) > _time(stopped["startedAt"])
          and not _contains_secret_material(journal.data)
          and not _contains_secret_material(stopped),
          "repair_physical_quiescence_unverified")
    return deepcopy(journal.data), deepcopy(stopped)


def _claim(intent, journal_digest, exit_digest):
    return dict(intentSha256=digest(intent), journalSha256=journal_digest, exitSha256=exit_digest)


def _result(intent, claim, manifest_sha, files):
    return dict(kind=RESULT_KIND, window=intent["window"], **claim,
                physicalManifestVerified=True, sourcePreserved=True,
                restoreIsolated=True, manifestSha256=manifest_sha,
                files=files, priorPhysicalReceiptSha256=PRIOR_PHYSICAL,
                inspectionReceiptSha256=INSPECTION, originalPlanSha256=ORIGINAL_PLAN,
                originSha256=intent["originSha256"], **AUTHORITY)


def physical_backup(destination, *, stable, intent, quiescence):
    """One attempt, only while the exact root coordinator proves cold HOLD.

    No arbitrary restore target, data edit, network call or semantic PASS.
    """
    destination = Path(destination)
    _, book = _book(destination, intent)
    _need(stable() is True, "repair_apply_physical_guard_changed")
    _need(all(not os.path.lexists(destination / f) for f in
              (STARTED, RESULT, MANIFEST, "data", "restore-isolated")),
          "repair_apply_physical_already_started")
    # The coordinator verifies both prior copies and semantic origin before
    # drain. Reverify immutable old receipt metadata while cold; no expensive
    # prior-content read is repeated while production is paused.
    old = _prior_evidence(verify_copies=False)
    source = Path(DATOMIC_SOURCE)
    witness = _check_quiescence(intent, quiescence)
    inventory = _observed(intent, source)
    files = _tree(source)
    free = shutil.disk_usage(destination).free
    _need(admit(inventory[2], inventory[1], source, destination / "data",
                free, _dir_bytes(source))["admitted"] is True,
          "repair_apply_physical_capacity_or_path_refused")

    def gate():
        _need(stable() is True and _book(destination, intent)[1].read(INTENT) == intent
              and _check_quiescence(intent, quiescence) == witness
              and _observed(intent, source)[:2] == inventory[:2]
              and _prior_evidence(verify_copies=False) == old,
              "repair_apply_physical_guard_changed")

    gate()
    claim = _claim(intent, *(digest(x) for x in witness))
    # Preserve immutable exact pre-reopen journal bytes by canonical value,
    # including its actual updatedAt (not inferred from the last event).
    book.seal(STARTED, {**claim, "journal": witness[0], "exit": witness[1]})
    _copy(source, destination / "data", files)
    gate()
    raw = _manifest_bytes(files)
    _need(len(raw) <= 64 * 1024 * 1024, "repair_apply_physical_manifest_untrusted")
    _write_manifest(destination / MANIFEST, raw)
    # Reconstruct the isolated restore from the verified backup, never from
    # the live volume twice or onto the live volume.
    _copy(destination / "data", destination / "restore-isolated", files)
    gate()
    _need(_tree(source) == files and _tree(destination / "data") == files
          and _tree(destination / "restore-isolated") == files
          and _read_manifest(destination / MANIFEST) == raw,
          "repair_apply_physical_copy_divergent")
    gate()
    receipt = _result(intent, claim, hashlib.sha256(raw).hexdigest(), len(files))
    book.seal(RESULT, receipt)
    _need(book.read(RESULT) == receipt and _prior_evidence(verify_copies=False) == old and stable() is True, "repair_apply_physical_guard_changed")
    return receipt


def verify_physical_receipt(destination, intent, journal_digest, exit_digest):
    """Check exact retained copies, not the reopened live Datomic volume."""
    destination = Path(destination)
    _, book = _book(destination, intent)
    _prior_evidence(verify_copies=True)
    _need(all(isinstance(x, str) and HEX.fullmatch(x) for x in (journal_digest, exit_digest)),
          "repair_apply_physical_receipt_unbound")
    claim = _claim(intent, journal_digest, exit_digest)
    started = book.read(STARTED)
    _need(type(started) is dict and set(started) == set(claim) | {"journal", "exit"}
          and all(started[k] == v for k,v in claim.items())
          and type(started["journal"]) is dict and type(started["exit"]) is dict,
          "repair_apply_physical_receipt_unbound")
    witness = _check_quiescence(intent, lambda:(SimpleNamespace(data=started["journal"]), started["exit"]))
    _need(tuple(digest(x) for x in witness) == (journal_digest, exit_digest),
          "repair_apply_physical_receipt_unbound")
    raw = _read_manifest(destination / MANIFEST)
    files = _tree(destination / "data")
    _need(_manifest_bytes(files) == raw and _tree(destination / "restore-isolated") == files,
          "repair_apply_physical_receipt_unbound")
    expected = _result(intent, claim, hashlib.sha256(raw).hexdigest(), len(files))
    _need(book.read(RESULT) == expected, "repair_apply_physical_receipt_unbound")
    return expected
