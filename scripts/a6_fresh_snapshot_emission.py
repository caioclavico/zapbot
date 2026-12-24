"""Candidate sealed handoff (root-internal; not an operator CLI)."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import os
import re
import secrets

from a6_snapshot_backup import GCE, NAME, ID, _time, digest, ProductionBackupError, require_retained
from a6_snapshot_archive_link import ArchiveBinding, ComputeRead, issue_linked, _bound, LINK, backup_window, origin_fields, read_origin, origin_kwargs
from a6_rollback_replacement import Book, source_fingerprint

ATTEMPT = "snapshot-emission-attempt.json"
SEALED = "snapshot-emission-sealed.json"


def need(ok, reason):
    if not ok:
        raise ProductionBackupError(reason)


def begin(destination, *, project, zone, snapshot_name, failed_window=None, completed_window=None, original, stable):
    need(os.geteuid() == 0 and stable() is True, "fresh_snapshot_guard_unavailable")
    need(all(isinstance(x, str) and NAME.fullmatch(x) for x in (project, zone, snapshot_name)),
         "fresh_snapshot_intent_invalid")
    origin = origin_fields(failed_window=failed_window, completed_window=completed_window)
    b = Book(destination)
    need(not any(os.path.lexists(Path(destination) / n) for n in
                 (ATTEMPT, SEALED, "gce-snapshot-attestation.json", "snapshot-archive-link.json")),
         "fresh_snapshot_window_already_used")
    a = {"nonce": secrets.token_hex(32), "startedAt": datetime.now(timezone.utc).isoformat(),
         "window": Path(destination).name, "project": project, "zone": zone, "snapshot": snapshot_name,
         **origin, "original": source_fingerprint(original)}
    b.seal(ATTEMPT, a)
    return a["nonce"]


class SnapshotOperationRead(ComputeRead):
    def global_operation(self, name):
        need(isinstance(name, str) and re.fullmatch(r"[a-z0-9-]{1,100}", name),
             "fresh_snapshot_operation_name_invalid")
        result = self._get("global/operations/" + name)
        need(result.get("name") == name, "fresh_snapshot_operation_name_divergent")
        return result


def _completed_target(a, op):
    prefix = GCE + "projects/" + a["project"] + "/global/"
    op_name = op.get("name", "")
    need(isinstance(op_name, str) and re.fullmatch(r"[a-z0-9-]{1,100}", op_name)
         and op.get("selfLink") == prefix + "operations/" + op_name
         and op.get("targetLink") == prefix + "snapshots/" + a["snapshot"]
         and op.get("kind") == "compute#operation" and op.get("status") == "DONE"
         and op.get("operationType") == "insert"
         and not op.get("zone") and not op.get("region") and not op.get("error")
         and not op.get("httpErrorStatusCode")
         and ID.fullmatch(str(op.get("targetId", "")))
         and _time(op.get("insertTime")) >= _time(a["startedAt"]),
         "fresh_snapshot_operation_not_confirmed")
    return str(op["targetId"])


def emit(destination, *, nonce, provider, operation, source_disk_name, restored_disk_name,
         restored_disk_zone, observe, stable, historical_claim=None):
    need(os.geteuid() == 0 and stable() is True, "fresh_snapshot_guard_unavailable")
    b = Book(destination)
    a = b.read(ATTEMPT)
    need(a is not None and a.get("nonce") == nonce and a.get("window") == Path(destination).name
         and provider.project == a.get("project") and provider.zone == a.get("zone")
         and not any(os.path.lexists(Path(destination) / n) for n in
                     (SEALED, "gce-snapshot-attestation.json", "snapshot-archive-link.json")),
         "fresh_snapshot_attempt_divergent")
    origin = read_origin(a)
    claim=b.read("completed-recovery-postsubmit-claim.json")
    need((historical_claim is None and claim is None) or
         (isinstance(historical_claim,str) and re.fullmatch(r"[a-f0-9]{64}",historical_claim)
          and "completedRecoveryWindow" in origin and type(claim) is dict and digest(claim)==historical_claim),
         "fresh_snapshot_historical_claim_unverified")
    op = provider.global_operation(operation)
    need(op.get("name") == operation, "fresh_snapshot_operation_name_divergent")
    target_id = _completed_target(a, op)

    class BoundProvider:
        project = provider.project
        zone = provider.zone

        def disk(self, name, *, zone=None):
            return provider.disk(name, zone=zone)

        def snapshot(self, name):
            row = provider.snapshot(name)
            need(name == a["snapshot"] and row.get("id") == target_id
                 and _time(row.get("creationTimestamp")) >= _time(a["startedAt"]),
                 "fresh_snapshot_identity_divergent")
            return row

    obs = observe()
    need(_time(obs["observed_exit"].get("finishedAt")) >= _time(a["startedAt"])
         and obs.get("old_before") == obs.get("old_after") == a["original"]
         and stable() is True, "fresh_snapshot_observation_divergent")
    if historical_claim is not None:
        obs={**obs,"historical_claim":historical_claim}
    result = issue_linked(destination, **origin_kwargs(origin), provider=BoundProvider(),
                          source_disk_name=source_disk_name, snapshot_name=a["snapshot"],
                          restored_disk_name=restored_disk_name, restored_disk_zone=restored_disk_zone, **obs)
    record, proof = _bound(destination, obs["volume"], **origin_kwargs(origin))
    need(record["snapshot"]["id"] == target_id and record.get("historicalClaimSha256")==historical_claim
         and stable() is True, "fresh_snapshot_seal_divergent")
    seal={"attempt":digest(a),"snapshot":digest(record["snapshot"]),"proof":proof}
    if historical_claim is not None:
        need(digest(b.read("completed-recovery-postsubmit-claim.json"))==historical_claim,
             "fresh_snapshot_historical_claim_unverified")
        seal["historicalClaimSha256"]=historical_claim
    b.seal(SEALED,seal)
    return result


def _checked_seal(destination, volume, failed_window=None, *, completed_window=None):
    b = Book(destination)
    a, seal = b.read(ATTEMPT), b.read(SEALED)
    need(a is not None and seal is not None, "fresh_snapshot_archive_seal_required")
    origin = read_origin(a)
    if failed_window is not None or completed_window is not None:
        need(origin == origin_fields(failed_window=failed_window, completed_window=completed_window),
             "fresh_snapshot_archive_attempt_divergent")
    record, proof = _bound(destination, volume, **origin_kwargs(origin))
    expected_seal={"attempt":digest(a),"snapshot":digest(record["snapshot"]),"proof":proof}
    claim=b.read("completed-recovery-postsubmit-claim.json")
    if "historicalClaimSha256" in seal or "historicalClaimSha256" in record:
        need(type(claim) is dict and "completedRecoveryWindow" in origin
             and seal.get("historicalClaimSha256")==record.get("historicalClaimSha256")==digest(claim),
             "fresh_snapshot_historical_claim_unverified")
        expected_seal["historicalClaimSha256"]=digest(claim)
    else:
        need(claim is None,"fresh_snapshot_historical_claim_unverified")
    need(origin == read_origin(b.read(LINK))
         and a.get("window") == Path(destination).name
         and record["snapshot"]["name"] == a.get("snapshot")
         and record["previousSha256"] == a.get("original")
         and _time(record["snapshot"]["creationTimestamp"]) >= _time(a["startedAt"])
         and seal == expected_seal,
         "fresh_snapshot_archive_attempt_divergent")
    return a, seal


def _selection_name(failed_window=None, *, completed_window=None):
    origin = origin_fields(failed_window=failed_window, completed_window=completed_window)
    if "completedRecoveryWindow" in origin:
        return "snapshot-completed-recovery-selected-" + origin["completedRecoveryWindow"] + ".json"
    return "snapshot-selected-" + origin["failedWindow"] + ".json"


def select_issued(destination, volume, failed_window=None, nonce=None, proof=None, stable=None, *, completed_window=None):
    need(os.geteuid() == 0 and stable is not None and stable() is True, "fresh_snapshot_guard_unavailable")
    origin = origin_fields(failed_window=failed_window, completed_window=completed_window)
    a, seal = _checked_seal(destination, volume, **origin_kwargs(origin))
    need(isinstance(nonce, str) and re.fullmatch(r"[a-f0-9]{64}", nonce)
         and isinstance(proof, str) and re.fullmatch(r"[a-f0-9]{64}", proof)
         and a["nonce"] == nonce and seal["proof"] == proof, "fresh_snapshot_selection_divergent")
    Book(Path(destination).parent).seal(_selection_name(**origin_kwargs(origin)),
                                        {"window": Path(destination).name, "attempt": seal["attempt"], "proof": proof})
    need(stable() is True, "fresh_snapshot_guard_unavailable")


def _require_selection(destination, a, seal):
    chosen = Book(Path(destination).parent).read(_selection_name(**origin_kwargs(a)))
    need(chosen == {"window": Path(destination).name, "attempt": seal["attempt"],
                    "proof": seal["proof"]}, "fresh_snapshot_selection_missing_or_divergent")


def _require_historical_completion(destination,seal,*,issuing_claim=None):
    """Never consume a partially issued historical selection outside its issuer."""
    claim=seal.get("historicalClaimSha256")
    if claim is None:
        need(issuing_claim is None,"fresh_snapshot_historical_claim_unverified")
        return
    book=Book(destination)
    final=book.read("completed-recovery-postsubmit-proof.json")
    if issuing_claim is not None:
        need(os.geteuid()==0 and issuing_claim==claim and final is None,
             "fresh_snapshot_historical_claim_unverified")
        return
    extra=book.read("completed-recovery-additional-holder-final.json")
    claim_record=book.read("completed-recovery-postsubmit-claim.json")
    intent=book.read("completed-recovery-maintenance-intent.json")
    normal=(type(claim_record) is dict and claim_record.get("kind")=="odisseu-a6-sealed-reopened-normal-deploy-v1")
    if normal:
        need(type(intent) is dict and intent.get("kind")=="odisseu-a6-completed-deploy-maintenance-v1"
             and "additional" not in intent and extra is None
             and final=={"claimSha256":claim,"snapshotProofSha256":seal["proof"]},
             "fresh_snapshot_historical_completion_unverified")
    else:
        need(type(claim_record) is dict and claim_record.get("kind")=="odisseu-a6-sealed-reopened-recovery-v1"
             and type(intent) is dict and intent.get("kind")=="odisseu-a6-completed-recovery-maintenance-v1"
             and type(final) is dict and type(extra) is dict
             and final=={"claimSha256":claim,"snapshotProofSha256":seal["proof"],
                        "additionalHolderProofSha256":digest(extra)},
             "fresh_snapshot_historical_completion_unverified")


def require_committed_selection(backup_root, volume, proof, *, failed_window=None, completed_window=None):
    root = Path(backup_root)
    book = Book(root)
    expected = None
    if failed_window is not None or completed_window is not None:
        expected = origin_fields(failed_window=failed_window, completed_window=completed_window)
    matches = []
    paths = [*root.glob("snapshot-selected-gha-*.json"),
             *root.glob("snapshot-completed-recovery-selected-gha-*.json")]
    for path in paths:
        chosen = book.read(path.name)
        if not chosen or chosen.get("proof") != proof:
            continue
        dest = backup_window(root, chosen.get("window"))
        a, seal = _checked_seal(dest, volume)
        origin = read_origin(a)
        need(path.name == _selection_name(**origin_kwargs(origin)), "fresh_snapshot_selection_divergent")
        _require_selection(dest, a, seal)
        _require_historical_completion(dest,seal)
        need(expected is None or origin == expected, "fresh_snapshot_selection_divergent")
        matches.append(chosen)
    need(len(matches) == 1, "fresh_snapshot_selection_missing_or_divergent")


def fresh_status(destination, volume, provider, *, failed_window=None, completed_window=None, _issuing_claim=None):
    a, seal = _checked_seal(destination, volume, failed_window, completed_window=completed_window)
    _require_selection(destination, a, seal)
    _require_historical_completion(destination,seal,issuing_claim=_issuing_claim)
    current = require_retained(destination, volume, provider.snapshot)
    need(current["proofSha256"] == seal["proof"], "fresh_snapshot_selection_divergent")
    return current | {"archiveLinked": True}


class FreshArchiveBinding(ArchiveBinding):
    def proof(self, original):
        a, seal = _checked_seal(self.destination, self.volume, **origin_kwargs(self.origin))
        _require_selection(self.destination, a, seal)
        _require_historical_completion(self.destination,seal)
        return super().proof(original)


# A second stopped holder is not the primary predecessor. A typed maintenance
# intent, the same cold window evidence, and its own immutable proof are all
# required before it can reach the existing replacement callbacks.
ADDITIONAL_COLD = "completed-recovery-additional-holder-cold.json"
ADDITIONAL_FINAL = "completed-recovery-additional-holder-final.json"
ADDITIONAL_KIND = "odisseu-a6-completed-recovery-additional-holder-v1"
ADDITIONAL_PROOF_KIND = "odisseu-a6-completed-recovery-additional-holder-proof-v1"
_COMPLETED_INTENT = "completed-recovery-maintenance-intent.json"
_COMPLETED_KIND = "odisseu-a6-completed-recovery-maintenance-v1"
_COLD_SOURCE = "cold-source-observation.json"


def _hash64(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _additional_intent(book, completed_window):
    expected = origin_fields(completed_window=completed_window)
    attempt = book.read(ATTEMPT)
    intent = book.read(_COMPLETED_INTENT)
    need(read_origin(attempt) == expected and attempt.get("window") == book.path.name
         and isinstance(intent, dict) and intent.get("kind") == _COMPLETED_KIND
         and intent.get("completedWindow") == completed_window
         and intent.get("attemptSha256") == digest(attempt)
         and intent.get("original") == attempt.get("original"),
         "fresh_snapshot_additional_intent_unbound")
    target = intent.get("additional")
    need(isinstance(target, dict) and set(target) == {"name", "id", "image", "fingerprint", "sourceFingerprint"}
         and isinstance(target["name"], str)
         and re.fullmatch(r"odisseu-a6-jvm-rollback-[0-9a-f]{12,40}", target["name"])
         and _hash64(target["id"]) and _hash64(target["fingerprint"]) and _hash64(target["sourceFingerprint"])
         and isinstance(target["image"], str) and re.fullmatch(r"sha256:[0-9a-f]{64}", target["image"])
         and target["sourceFingerprint"] != attempt["original"],
         "fresh_snapshot_additional_target_unbound")
    live, previous = intent.get("live"), intent.get("previous")
    need(isinstance(live, dict) and set(live) == {"jvm", "node"}
         and isinstance(previous, dict) and set(previous) == {"jvm", "node"}
         and all(isinstance(row, dict) and _hash64(row.get("id"))
                 for row in (*live.values(), *previous.values()))
         and len({row["id"] for row in (*live.values(), *previous.values())} | {target["id"]}) == 5
         and live["jvm"].get("image") == target["image"]
         and previous["jvm"].get("image") != target["image"],
         "fresh_snapshot_additional_target_not_distinct")
    return attempt, intent, target


def _check_additional_holder(holder, target, volume):
    from a6_rollback_replacement import clean_stopped, original_mount
    from a6_retained_rollback import fingerprint
    need(isinstance(holder, dict) and holder.get("Id") == target["id"]
         and holder.get("Image") == target["image"] and holder.get("Name") == "/" + target["name"],
         "fresh_snapshot_additional_holder_divergent")
    clean_stopped(holder, "exited")
    original_mount(holder, volume)
    need(fingerprint(holder, "jvm", volume) == target["fingerprint"]
         and source_fingerprint(holder) == target["sourceFingerprint"],
         "fresh_snapshot_additional_holder_divergent")
    return True


def seal_completed_additional_holder_cold(destination, *, completed_window, volume, holder_before,
                                           holder_after, cold_state, stable):
    """Seal the exact additionally authorized holder *during* protected cold observation."""
    need(os.geteuid() == 0 and stable() is True, "fresh_snapshot_guard_unavailable")
    book = Book(destination)
    attempt, intent, target = _additional_intent(book, completed_window)
    # Do not certify observation retroactively, even if a provider operation
    # was only submitted and the signed primary receipt is not yet complete.
    from a6_snapshot_window_producer import INTENT, ACCEPTED, OPERATION, WAIT
    need(not any(os.path.lexists(Path(destination) / key) for key in (
        INTENT, ACCEPTED, OPERATION, WAIT, SEALED, LINK, "gce-snapshot-attestation.json", ADDITIONAL_FINAL)),
         "fresh_snapshot_additional_cold_too_late")
    _check_additional_holder(holder_before, target, volume)
    _check_additional_holder(holder_after, target, volume)
    cold = book.read(_COLD_SOURCE)
    need(isinstance(cold, dict) and isinstance(cold_state, dict)
         and set(cold_state) == {"attempt", "journal", "exit", "finishedAt", "sourceManifest", "audit"}
         and cold_state["attempt"] == digest(attempt) and cold.get("attempt") == cold_state["attempt"]
         and all(_hash64(cold_state[k]) for k in ("attempt", "journal", "exit", "sourceManifest", "audit"))
         and all(cold.get(k) == cold_state[k] for k in ("journal", "exit", "sourceManifest"))
         and cold.get("original") == attempt["original"]
         and isinstance(cold.get("audit"), dict) and cold["audit"].get("status") == "PASS"
         and _hash64(cold["audit"].get("logicalSha256")) and digest(cold["audit"]) == cold_state["audit"]
         and _time(cold_state["finishedAt"]) >= _time(attempt["startedAt"])
         and stable() is True, "fresh_snapshot_additional_cold_unbound")
    record = {"kind": ADDITIONAL_KIND, "completedWindow": completed_window,
              "attemptSha256": digest(attempt), "maintenanceIntentSha256": digest(intent),
              "volume": volume, "holder": target, "coldState": cold_state,
              "primaryColdSha256": digest(cold)}
    book.seal(ADDITIONAL_COLD, record)
    need(stable() is True, "fresh_snapshot_guard_unavailable")
    return record


def _checked_additional_cold(destination, volume, completed_window):
    book = Book(destination)
    attempt, intent, target = _additional_intent(book, completed_window)
    record = book.read(ADDITIONAL_COLD)
    source = book.read(_COLD_SOURCE)
    need(isinstance(record, dict) and isinstance(source, dict)
         and set(record) == {"kind", "completedWindow", "attemptSha256", "maintenanceIntentSha256",
                             "volume", "holder", "coldState", "primaryColdSha256"}
         and record["kind"] == ADDITIONAL_KIND and record["completedWindow"] == completed_window
         and record["attemptSha256"] == digest(attempt) and record["maintenanceIntentSha256"] == digest(intent)
         and record["volume"] == volume and record["holder"] == target
         and record["primaryColdSha256"] == digest(source),
         "fresh_snapshot_additional_cold_unbound")
    state = record["coldState"]
    need(isinstance(state, dict) and set(state) == {"attempt", "journal", "exit", "finishedAt", "sourceManifest", "audit"}
         and state["attempt"] == digest(attempt) and source.get("attempt") == digest(attempt)
         and source.get("original") == attempt["original"]
         and all(_hash64(state[k]) for k in ("attempt", "journal", "exit", "sourceManifest", "audit"))
         and all(source.get(k) == state[k] for k in ("journal", "exit", "sourceManifest"))
         and isinstance(source.get("audit"), dict) and source["audit"].get("status") == "PASS"
         and _hash64(source["audit"].get("logicalSha256")) and digest(source["audit"]) == state["audit"]
         and _time(state["finishedAt"]) >= _time(attempt["startedAt"]),
         "fresh_snapshot_additional_cold_unbound")
    return attempt, record, source


def _additional_final_value(destination, volume, completed_window):
    attempt, cold, source = _checked_additional_cold(destination, volume, completed_window)
    a, seal = _checked_seal(destination, volume, completed_window=completed_window)
    _require_selection(destination, a, seal)
    receipt, proof = _bound(destination, volume, completed_window=completed_window)
    state = cold["coldState"]
    need(a == attempt and seal["proof"] == proof
         and receipt.get("sourcePreserved") is True and receipt.get("restoreIsolated") is True
         and receipt.get("manifestSha256") == state["sourceManifest"]
         and receipt.get("logicalSha256") == source["audit"]["logicalSha256"]
         and receipt.get("journalSha256") == state["journal"]
         and receipt.get("voluntaryExitSha256") == state["exit"]
         and _time(state["finishedAt"]) <= _time(receipt["snapshot"]["creationTimestamp"]),
         "fresh_snapshot_additional_receipt_unbound")
    return {"kind": ADDITIONAL_PROOF_KIND, "completedWindow": completed_window,
            "window": Path(destination).name, "volume": volume,
            "attemptSha256": digest(attempt), "coldSha256": digest(cold),
            "primaryProofSha256": proof, "holder": cold["holder"]}


def finalize_completed_additional_holder(destination, *, completed_window, volume, holder, provider, stable, _issuing_claim=None):
    """Only a selected authentic primary cold/restore proof can finalize this sidecar."""
    need(os.geteuid() == 0 and stable() is True, "fresh_snapshot_guard_unavailable")
    final = _additional_final_value(destination, volume, completed_window)
    _check_additional_holder(holder, final["holder"], volume)
    live = fresh_status(destination, volume, provider, completed_window=completed_window,_issuing_claim=_issuing_claim)
    need(live["proofSha256"] == final["primaryProofSha256"] and stable() is True,
         "fresh_snapshot_additional_retention_unverified")
    need(digest(final) != final["primaryProofSha256"], "fresh_snapshot_additional_proof_not_distinct")
    Book(destination).seal(ADDITIONAL_FINAL, final)
    need(stable() is True, "fresh_snapshot_guard_unavailable")
    return digest(final)


def _checked_additional_final(destination, volume, completed_window):
    final = _additional_final_value(destination, volume, completed_window)
    need(Book(destination).read(ADDITIONAL_FINAL) == final
         and digest(final) != final["primaryProofSha256"], "fresh_snapshot_additional_final_unbound")
    return final


class CompletedAdditionalHolderBinding(ArchiveBinding):
    """Additional holder replacement may consume only its distinct cold sidecar proof."""
    def __init__(self, destination, volume, *, provider, completed_window):
        super().__init__(destination, volume, provider=provider, completed_window=completed_window)

    def proof(self, original):
        final = _checked_additional_final(self.destination, self.volume, self.completed_window)
        _check_additional_holder(original, final["holder"], self.volume)
        live = fresh_status(self.destination, self.volume, self.provider, completed_window=self.completed_window)
        need(live["proofSha256"] == final["primaryProofSha256"], "fresh_snapshot_additional_retention_unverified")
        return digest(final)

    def park(self, *, book, daemon_apparmor=False, **operations):
        final = _checked_additional_final(self.destination, self.volume, self.completed_window)
        need(operations.get("previous_name") == final["holder"]["name"],
             "fresh_snapshot_additional_park_scope")
        return super().park(book=book, daemon_apparmor=daemon_apparmor, **operations)


def require_completed_additional_selection(backup_root, volume, proof, *, completed_window,
                                           holder_id=None, provider=None):
    """Verify a committed additional receipt's unique selected primary and distinct proof.

    A root-only read for future retention reconciliation. A supplied provider
    also requires fresh GCE snapshot retention; park always requires it.
    """
    need(_hash64(proof), "fresh_snapshot_additional_final_unbound")
    root = Path(backup_root)
    chosen = Book(root).read(_selection_name(completed_window=completed_window))
    need(isinstance(chosen, dict), "fresh_snapshot_additional_selection_missing")
    destination = backup_window(root, chosen.get("window"))
    final = _checked_additional_final(destination, volume, completed_window)
    need(digest(final) == proof and (holder_id is None or final["holder"]["id"] == holder_id),
         "fresh_snapshot_additional_selection_divergent")
    require_committed_selection(root, volume, final["primaryProofSha256"], completed_window=completed_window)
    if provider is not None:
        live = fresh_status(destination, volume, provider, completed_window=completed_window)
        need(live["proofSha256"] == final["primaryProofSha256"], "fresh_snapshot_additional_retention_unverified")
    return final
