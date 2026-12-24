"""Separate cold-snapshot evidence. Never authorizes a file-copy T0 substitute.

The privileged coordinator obtains the GCE documents from authenticated
Compute observations, not from request JSON. The read-only admin API cannot
issue receipts. The full receipt stays root-private; status exposes no IDs.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat

from a6_production_backup import ProductionBackupError
from a6_production_deploy import shutdown_witness

NAME = re.compile(r"[a-z][a-z0-9-]{0,62}\Z")
WINDOW = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")
ID = re.compile(r"[0-9]{1,32}\Z")
HASH = re.compile(r"[0-9a-f]{64}\Z")
GCE = "https://www.googleapis.com/compute/v1/"
SNAPSHOT_FIELDS = {"name", "id", "sourceDisk", "sourceDiskId", "status", "creationTimestamp", "selfLink"}
PROTOCOL = "odisseu-a6-cold-gce-snapshot-v1"


def _need(ok, reason):
    if not ok:
        raise ProductionBackupError(reason)


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _time(value):
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if result.tzinfo is not None:
            return result.astimezone(timezone.utc)
    except (ValueError, TypeError, AttributeError, OverflowError):
        pass
    raise ProductionBackupError("snapshot_timing_invalid")


def _snapshot(row, project, source_link, disk_id):
    _need(isinstance(row, dict) and SNAPSHOT_FIELDS <= set(row), "snapshot_identity_unregistered")
    obj = {key: row[key] for key in SNAPSHOT_FIELDS}
    _need(bool(NAME.fullmatch(str(obj["name"])) and ID.fullmatch(str(obj["id"])) and
               ID.fullmatch(str(disk_id))) and obj["selfLink"] == GCE + f"projects/{project}/global/snapshots/{obj['name']}"
          and obj["sourceDisk"] == source_link and obj["sourceDiskId"] == disk_id
          and obj["status"] == "READY", "snapshot_identity_mismatch")
    return obj


def _manifest(value):
    return (isinstance(value, dict) and bool(value) and all(
        isinstance(path, str) and all(p not in ("", "..", ".") for p in path.split("/"))
        and isinstance(sha, str) and HASH.fullmatch(sha) for path, sha in value.items()))


def _private(path, directory=False):
    info = path.lstat()
    _need(path.resolve(strict=True) == path and info.st_uid == 0 and (
        (stat.S_ISDIR(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o700) if directory else
        (stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o600 and info.st_nlink == 1)),
        "snapshot_receipt_permissions")


def _receipt_path(destination):
    destination = Path(destination)
    _need(destination.is_absolute() and bool(WINDOW.fullmatch(destination.name)), "snapshot_window_invalid")
    _private(destination.parent, True)
    _private(destination, True)
    return destination / "gce-snapshot-attestation.json"


def issue(destination, *, project, zone, source, snapshot, restored_disk, journal, observed_exit,
          source_manifest, restore_manifest, expected_audit, observed_audit, restore_readonly,
          old_before, old_after, volume, historical_claim=None):
    """Seal facts observed by the trusted coordinator while shutdown still holds."""
    path = _receipt_path(destination)
    _need(os.geteuid() == 0, "backup_root_required")
    _need(bool(NAME.fullmatch(project) and NAME.fullmatch(zone) and NAME.fullmatch(str(source.get("name")))),
          "snapshot_source_invalid")
    source_link = GCE + f"projects/{project}/zones/{zone}/disks/{source['name']}"
    _need(source.get("selfLink") == source_link, "snapshot_source_invalid")
    snap = _snapshot(snapshot, project, source_link, source.get("id"))
    _need(isinstance(observed_exit, dict) and set(observed_exit) == {
        "running", "pid", "exitCode", "containerId", "startedAt", "finishedAt", "restartCount"}
        and observed_exit["running"] is False and type(observed_exit["pid"]) is int and
        observed_exit["pid"] == 0 and type(observed_exit["exitCode"]) is int and
        observed_exit["exitCode"] in (0, 143) and HASH.fullmatch(str(observed_exit["containerId"]))
        and journal.data.get("pending") is None and shutdown_witness(journal, observed_exit, "jvm"),
        "snapshot_quiescence_unverified")
    _need(_time(observed_exit["startedAt"]) < _time(observed_exit["finishedAt"])
          <= _time(snap["creationTimestamp"]), "snapshot_timing_invalid")
    _need(restored_disk.get("sourceSnapshot") == snap["selfLink"]
          and restored_disk.get("sourceSnapshotId") == snap["id"]
          and restored_disk.get("status") == "READY"
          and bool(ID.fullmatch(str(restored_disk.get("id"))))
          and restored_disk["id"] != source["id"] and restore_readonly is True,
          "snapshot_restore_identity_invalid")
    _need(_manifest(source_manifest) and source_manifest == restore_manifest, "snapshot_restore_manifest_mismatch")
    _need(isinstance(expected_audit, dict) and expected_audit == observed_audit
          and observed_audit.get("status") == "PASS"
          and bool(HASH.fullmatch(str(observed_audit.get("logicalSha256")))),
          "snapshot_restore_logic_mismatch")
    _need(old_before == old_after and bool(HASH.fullmatch(str(old_before))), "snapshot_previous_changed")
    record = {"protocol": PROTOCOL, "window": path.parent.name, "volume": volume,
              "snapshot": snap, "restoreDiskId": restored_disk["id"],
              "manifestSha256": digest(source_manifest), "files": len(source_manifest),
              "logicalSha256": observed_audit["logicalSha256"], "previousSha256": old_before,
              "journalSha256": digest(journal.data), "voluntaryExitSha256": digest(observed_exit),
              "sourcePreserved": True, "restoreIsolated": True}
    if historical_claim is not None:
        _need(isinstance(historical_claim,str) and HASH.fullmatch(historical_claim),
              "snapshot_historical_claim_invalid")
        record["historicalClaimSha256"]=historical_claim
    data = (json.dumps(record | {"proofSha256": digest(record)}, sort_keys=True) + "\n").encode()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as out:
        out.write(data)
        out.flush()
        os.fsync(out.fileno())
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    return status(destination, volume)


def _load(destination, volume):
    try:
        path = _receipt_path(destination)
        _private(path)
        _need(path.stat().st_size <= 16384, "snapshot_receipt_invalid")
        data = json.loads(path.read_text())
        proof = data.pop("proofSha256")
        _need(("historicalClaimSha256" not in data or HASH.fullmatch(str(data["historicalClaimSha256"])))
              and proof == digest(data) and data.get("protocol") == PROTOCOL and
              data.get("window") == path.parent.name and data.get("volume") == volume and
              set(data.get("snapshot", {})) == SNAPSHOT_FIELDS and data["snapshot"]["status"] == "READY"
              and bool(ID.fullmatch(str(data["snapshot"]["id"])) and NAME.fullmatch(str(data["snapshot"]["name"])))
              and type(data.get("files")) is int and data["files"] > 0
              and data.get("sourcePreserved") is True and data.get("restoreIsolated") is True and
              all(HASH.fullmatch(str(data.get(key))) for key in ("manifestSha256", "logicalSha256",
                  "previousSha256", "journalSha256", "voluntaryExitSha256")), "snapshot_receipt_invalid")
    except (FileNotFoundError, TypeError, KeyError, ValueError) as exc:
        raise ProductionBackupError("snapshot_receipt_invalid") from exc
    return data, proof


def status(destination, volume):
    record, proof = _load(destination, volume)
    return {"operation": "snapshot-status", "method": PROTOCOL,
            "window": record["window"], "volume": volume, "manifestVerified": True,
            "logicalVerified": True, "restoreIsolated": True, "sourcePreserved": True,
            "files": record["files"], "proofSha256": proof}


def require_retained(destination, volume, observe):
    """Revalidate from fresh authenticated Compute observation; no cache fallback."""
    data, _ = _load(destination, volume)
    snap = data["snapshot"]
    current = observe(snap["name"])
    _need(isinstance(current, dict) and all(current.get(k) == v for k, v in snap.items()),
          "snapshot_retention_unverified")
    return status(destination, volume)
