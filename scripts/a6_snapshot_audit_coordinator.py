"""Candidate root-only intake for a signed report from the isolated auditor."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile

from a6_fresh_snapshot_emission import ATTEMPT, Book, FreshArchiveBinding, emit, need, select_issued
from a6_production_deploy import shutdown_witness
from a6_snapshot_archive_link import origin_kwargs
from a6_restore_disk_observation import AUDIT_PROTOCOL, REPORT_FIELDS, verified_observation
from a6_snapshot_backup import HASH, ProductionBackupError, _manifest, _time

IDENTIFIER = re.compile(r"[0-9]{1,32}\Z")
LIMIT = 4 * 1024 * 1024


def _private_read(path, limit):
    path = Path(path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        s = os.fstat(f.fileno())
        need(stat.S_ISREG(s.st_mode) and s.st_uid == 0 and s.st_gid == 0 and s.st_nlink == 1
             and stat.S_IMODE(s.st_mode) == 0o600 and 0 < s.st_size <= limit,
             "isolated_audit_file_untrusted")
        raw = f.read(limit + 1)
        need(len(raw) == s.st_size, "isolated_audit_file_changed")
        return raw


def _check_report(raw, sig, *, key, expected_key, expected_auditor):
    need(len(sig) == 64 and hashlib.sha256(key).hexdigest() == expected_key,
         "isolated_audit_signer_divergent")
    try:
        with tempfile.TemporaryDirectory(prefix="a6-audit-verify-") as temp:
            p = Path(temp)
            for name, data in (("key", key), ("report", raw), ("sig", sig)):
                f = p / name
                f.write_bytes(data)
                f.chmod(0o600)
            r = subprocess.run(["/usr/bin/openssl", "pkeyutl", "-verify", "-pubin", "-rawin",
                                "-inkey", str(p / "key"), "-in", str(p / "report"), "-sigfile", str(p / "sig")],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               timeout=8, check=False, env={"PATH": "/usr/bin:/bin"})
            need(r.returncode == 0, "isolated_audit_signature_invalid")
        a = json.loads(raw)
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        raise ProductionBackupError("isolated_audit_report_unavailable") from e
    need(type(a) is dict and set(a) == REPORT_FIELDS and a.get("protocol") == AUDIT_PROTOCOL
         and a.get("auditor") == expected_auditor
         and json.dumps(a, sort_keys=True, separators=(",", ":")).encode() == raw,
         "isolated_audit_report_invalid")
    return a


def _observations(a, *, attempt, journal, observed_exit, baseline, snapshot_id, restore_id):
    need(isinstance(observed_exit, dict) and observed_exit.get("running") is False
         and type(observed_exit.get("pid")) is int and observed_exit["pid"] == 0
         and journal is not None and journal.data.get("pending") is None
         and shutdown_witness(journal, observed_exit, "jvm")
         and _time(observed_exit.get("finishedAt")) >= _time(attempt.get("startedAt")),
         "coordinator_quiescence_unverified")
    need(a.get("nonce") == attempt.get("nonce") and IDENTIFIER.fullmatch(str(snapshot_id))
         and IDENTIFIER.fullmatch(str(restore_id)) and a.get("snapshotId") == snapshot_id
         and a.get("restoreDiskId") == restore_id and a.get("restoreReadonly") is True,
         "isolated_audit_attempt_divergent")
    need(_manifest(baseline.get("source_manifest")) and a.get("checksums") == baseline["source_manifest"],
         "isolated_audit_checksums_divergent")
    logical = a.get("logicalAudit")
    need(isinstance(logical, dict) and logical == baseline.get("expected_audit")
         and logical.get("status") == "PASS" and HASH.fullmatch(str(logical.get("logicalSha256"))),
         "isolated_audit_logic_divergent")
    return {"journal": journal, "observed_exit": observed_exit, "source_manifest": baseline["source_manifest"],
            "restore_manifest": a["checksums"], "expected_audit": baseline["expected_audit"],
            "observed_audit": logical, "restore_readonly": True, "old_before": baseline["old_before"],
            "old_after": baseline["old_after"], "volume": baseline["volume"]}


def issue_and_check(destination, *, nonce, provider, operation, source_disk, restore_disk, restore_zone,
                    report_file, signature_file, key_file, pinned_key, auditor,
                    read_quiescence, read_source_baseline, read_original, stable, normal_intent=None):
    need(os.geteuid() == 0 and stable() is True, "coordinator_guard_unavailable")
    attempt = Book(destination).read(ATTEMPT)
    need(isinstance(attempt, dict) and attempt.get("nonce") == nonce, "coordinator_attempt_missing")
    origin = origin_kwargs(attempt)
    report = _check_report(_private_read(report_file, LIMIT), _private_read(signature_file, 64),
                           key=_private_read(key_file, 4096), expected_key=pinned_key, expected_auditor=auditor)
    need(source_disk != restore_disk or provider.zone != restore_zone, "isolated_audit_restore_equals_source")
    normal_args={}
    if normal_intent is not None:
        from a6_restore_disk_observation import normal_restore_attachment,disk_observation
        need(Book(destination).read("completed-recovery-maintenance-intent.json")==normal_intent and
             normal_intent.get("kind")=="odisseu-a6-completed-deploy-maintenance-v1" and
             normal_intent.get("restoreDiskName")==restore_disk,"isolated_audit_normal_intent_unverified")
        normal_args={"normal_completed_window":normal_intent["completedWindow"],"normal_cold_window":Path(destination).name}
    restored = verified_observation(report, attempt=attempt, provider=provider,
                                    restore_disk=restore_disk, restore_zone=restore_zone,**normal_args)
    def normal_guard():
        if normal_intent is None:
            return True
        current=disk_observation(provider.disk(restore_disk,zone=restore_zone),project=provider.project,zone=restore_zone,
              snapshot_name=attempt["snapshot"],snapshot_id=report["snapshotId"],restore_id=report["restoreDiskId"],**normal_args)
        need(current==restored,"isolated_audit_normal_restore_changed")
        normal_restore_attachment(provider,current,intent=normal_intent,cold_window=Path(destination).name)
        return True
    need(normal_guard(),"isolated_audit_normal_restore_unverified")
    parent_stable=stable
    def stable():
        return parent_stable() is True and normal_guard()

    class PinnedProvider:
        project = provider.project
        zone = provider.zone

        def global_operation(self, name):
            return provider.global_operation(name)

        def snapshot(self, name):
            need(name == attempt["snapshot"], "coordinator_snapshot_identity_changed")
            value = provider.snapshot(name)
            need(value.get("id") == report["snapshotId"] and
                 _time(value.get("creationTimestamp")) <= _time(report["observedAt"]),
                 "coordinator_snapshot_identity_changed")
            return value

        def disk(self, name, *, zone=None):
            if (name, zone) == (restore_disk, restore_zone):
                return dict(restored)
            need(name == source_disk and zone in (None, provider.zone),
                 "coordinator_disk_scope_divergent")
            return provider.disk(name, zone=zone)

    verified = PinnedProvider()

    def observe():
        snapshot = verified.snapshot(attempt["snapshot"])
        restored_row = verified.disk(restore_disk, zone=restore_zone)
        need(restored_row.get("sourceSnapshot") == snapshot.get("selfLink")
             and restored_row.get("sourceSnapshotId") == snapshot.get("id"), "isolated_audit_restore_origin_divergent")
        journal, exit_state = read_quiescence()
        return _observations(report, attempt=attempt, journal=journal, observed_exit=exit_state,
                             baseline=read_source_baseline(), snapshot_id=snapshot.get("id"),
                             restore_id=restored_row.get("id"))

    result = emit(destination, nonce=nonce, provider=verified, operation=operation,
                  source_disk_name=source_disk, restored_disk_name=restore_disk, restored_disk_zone=restore_zone,
                  observe=observe, stable=stable)
    from a6_rollback_replacement import source_fingerprint
    need(source_fingerprint(read_original()) == attempt["original"], "coordinator_archive_original_divergent")
    select_issued(destination, result["volume"], nonce=nonce, proof=result["proofSha256"],
                  stable=stable, **origin)
    proof = FreshArchiveBinding(destination, result["volume"], provider=provider, **origin).proof(read_original())
    need(proof == result["proofSha256"] and stable() is True, "coordinator_archive_proof_divergent")
    return result
